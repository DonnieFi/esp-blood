"""Independent LLVM replay and byte ledger for Flight. Offline inspection only."""
import argparse
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import re
from subprocess import check_output

from elftools.elf.elffile import ELFFile

from elf_ledger import (Ledger, MMIO, ROOT, definitions, digest, functions, relocate,
                        require, transfers)
from relay_ledger import LOWERED, OUTPUTS

BASE, ENTRY = 0x40860000, 0x40800000
RECORD = ROOT / "docs/firstlight/flight.json"


def replay(folder, files):
    def compare(name, *args):
        require(check_output([*args, "-o", "-"], cwd=folder) == files[name], "different " + name)

    compare("linked.bc", "llvm-link", *LOWERED, ROOT / "firmware/firstlight-machine/target.ll",
            ROOT / "firmware/supervised/control.ll")
    compare("machine.ll", "opt",
            "-internalize-public-api-list=_start,esp_app_main,trap,stack,esp_mmio_read32,esp_mmio_write32",
            "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify", "linked.bc", "-S")
    compare("machine.o", "llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=+m,+a,+c,+zicsr,+zifencei",
            "-target-abi=ilp32", "-O2", "-filetype=obj", "machine.ll")
    compare("relay.elf", "ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
            "--fatal-warnings", "-T", ROOT / "firmware/flight/ram.ld", "machine.o")
    for name, args in (("disassembly.txt", ("llvm-objdump", "-d")),
                       ("symbols.txt", ("llvm-nm", "-n", "-S"))):
        require(check_output([*args, "relay.elf"], cwd=folder).strip() == files[name].strip(),
                "different " + name)
    require(not check_output(["llvm-nm", "-u", "relay.elf"], cwd=folder).strip()
            and check_output(["llvm-nm", "-u", "machine.o"], cwd=folder).split()
            == [b"U", b"firstlight_start"], "unexpected import")


def sections(obj, elf, mapping, ledger, code):
    """Derive each address from input section order, size and alignment; replay relocations."""
    names = [".text.start", ".text", ".flash.text", ".iram1.text"]
    require(obj["e_type"] == "ET_REL" and
            {s.name for s in obj.iter_sections() if s["sh_flags"] & 4 and s["sh_size"]} == set(names),
            "unexpected input section")
    rows = re.findall(r"(?m)^([a-f0-9]+)\s+([a-f0-9]+)\s+([a-f0-9]+)\s+(\d+)\s+(\S+):\((\S+)\)$", mapping)
    require([r[-2:] for r in rows] == [("machine.o", name) for name in names + [".stack"]],
            "unexpected link input")
    symbols = elf.get_section_by_name(".symtab")
    entry, = symbols.get_symbol_by_name("firstlight_start")
    require(entry["st_shndx"] == "SHN_ABS" and entry["st_value"] == ENTRY, "wrong absolute start")
    end, starts = BASE, {}
    for va, pa, n, align, _, name in rows:
        section = obj.get_section_by_name(name)
        size, step = section["sh_size"], section["sh_addralign"]
        addr = 0x4086c000 if name == ".stack" else (end+step-1)//step*step
        require(addr == int(va, 16) == int(pa, 16) and (size, step) == (int(n, 16), int(align)),
                "section placement")
        if name == ".stack":
            require(size == 16384 and step == 16 and section["sh_type"] == "SHT_PROGBITS"
                    and section.data() == bytes(size)
                    and elf.get_section_by_name(name)["sh_type"] == "SHT_NOBITS", "stack")
            continue
        if addr != end:
            require(name == ".iram1.text" and step == 256 and not any(code[end-BASE:addr-BASE]),
                    "unexpected gap")
            ledger.assign(end, addr-end, "alignment")
        starts[name] = addr
        data = bytearray(section.data())
        rel = obj.get_section_by_name(".rela" + name)
        if rel:
            table = obj.get_section(rel["sh_link"])
            for r in rel.iter_relocations():
                sym = table.get_symbol(r["r_info_sym"]).name
                target, = symbols.get_symbol_by_name(sym)
                kind, off = r["r_info_type"], r["r_offset"]
                require(r["r_addend"] == 0 and kind in (17, 19, 26, 27), "unexpected relocation")
                relocate(data, off, addr+off, kind, sym, target["st_value"])
        end = addr+size
        require(code[addr-BASE:end-BASE] == data, "relocation mismatch")
    require(end == BASE+len(code), "unclaimed tail")
    require(functions(elf) == {fn: (starts[k]+a, n, ".text") for fn, (a, n, k) in functions(obj).items()},
            "symbol placement")


def guarded(rows, funcs):
    """Require each decision and instruction fence on every path to the fixed call.
    Calls are treated as returning. Dynamic tests, not this graph, check loop counts.
    """
    start, size, _ = funcs["esp_app_main"]
    edges, calls = {}, []
    for pc, (word, op, args) in rows.items():
        targets = [] if op in ("ret", "j") else [pc+len(word)]
        if op in ("jalr", "jr"):
            high = int.from_bytes(rows[pc-4][0], "little") & 0xfffff000
            low = int.from_bytes(word, "little", signed=True) >> 20
            if (pc-4+high+low) & 0xfffffffe == ENTRY:
                calls.append(pc)
        elif op.startswith("b") or op in ("j", "jal"):
            target = int(re.search(r"\b0x([0-9a-f]+)\b", args)[1], 16)
            require(target not in (BASE+0x13e, BASE+0x142), "branch after fence")
            # Unsigned less than zero cannot be true.
            if op != "jal" and not (op == "bltu" and ", zero," in args):
                targets.append(target)
        if start <= pc < start+size:
            edges[pc] = targets
    require(calls == [BASE+0x142], "unexpected outbound call")

    def reaches(exclude=None):
        todo, seen = [start], set()
        while todo:
            pc = todo.pop()
            if pc != exclude and pc not in seen:
                require(pc in edges, "unmodeled escape")
                seen.add(pc)
                todo.extend(edges[pc])
        return calls[0] in seen

    require(reaches(), "no call path")
    for offset, op, failure in ((0x52, "beqz", 0x14a), (0x9c, "bne", 0x14a),
                                (0x104, "bne", 0x148), (0x126, "bne", 0x14a),
                                (0x138, "beqz", 0x14a), (0x13a, "fence.i", None)):
        pc = BASE+offset
        require(rows[pc][1] == op and not reaches(pc), "missing guard")
        if failure is not None:
            require(edges[pc][-1] == BASE+failure, "changed refusal")


def attribute(files):
    obj, elf = (ELFFile(BytesIO(files[k])) for k in ("machine.o", "relay.elf"))
    ledger = Ledger(elf)
    code = ledger.parts[BASE]
    require(elf["e_entry"] == BASE and len(code) == 782 and elf.get_section_by_name(".text").data() == code
            and [(s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_memsz"], s.data())
                 for s in elf.iter_segments(type="PT_LOAD")] ==
            [(BASE, BASE, 5, len(code), code), (0x4086c000, 0x4086c000, 6, 16384, b"")],
            "unexpected Flight image")
    sections(obj, elf, files["relay.map"].decode(), ledger, code)
    roots = [files[k].decode() for k in LOWERED]
    names = set.union(*(definitions(ir) for ir in roots))
    ir, funcs = files["machine.ll"].decode(), functions(elf)
    require(all(" asm " not in root for root in roots) and not names & MMIO and
            names | MMIO == definitions(ir) == funcs.keys() and ir.count(" volatile ") == 2,
            "untracked helper")
    require(funcs["_start"][:2] == (BASE, 44) and funcs["trap"][:2] == (BASE+0x300, 14)
            and funcs["esp_app_main"][:2] == (BASE+52, 296), "entry or trap")
    for offset, pattern in (
        (0, "30047073 30401073 0000100f 40860537 30050513 30551073 305025f3 "
            "00a59763 40870137 010000ef a001 a001 4108 8082 c10c 8082"),
        (0x13a, "0000100f fffa0097 ec2080e7 a001"),
        (0x300, "342022f3 34102373 343023f3 a001"),
    ):
        expected = b"".join(bytes.fromhex(w)[::-1] for w in pattern.split())
        require(code[offset:offset+len(expected)] == expected, "critical instruction changed")
    rows, decoded, inline = {}, {}, Counter()
    for m in re.finditer(r"^([0-9a-f]+):\s+([0-9a-f]{4,8})\s+(\S+)(.*)",
                         files["disassembly.txt"].decode(), re.M):
        pc = int(m[1], 16)
        require(pc not in rows, "duplicate decode")
        rows[pc] = bytes.fromhex(m[2])[::-1], m[3], m[4]
    for name, (addr, size, _) in funcs.items():
        pc = addr
        while pc < addr+size:
            word, op, operands = rows[pc]
            n = 4 if word[0] & 3 == 3 else 2
            require(n == len(word) and pc+n <= addr+size and code[pc-BASE:pc-BASE+n] == word
                    and not re.search(r"\b(gp|tp|wfi)\b", op+operands), "instruction or ABI drift")
            if op.startswith("csr") or op == "fence.i" or pc == BASE+36:
                owner = "assembly"
                inline[op] += 1
            elif name in MMIO or pc in (BASE+12, BASE+16, BASE+32):
                owner = "glue"
            else:
                require(name in names, "unknown origin")
                owner = "blood_root"
            ledger.assign(pc, n, owner)
            decoded[pc] = rows[pc]
            pc += n
    transfers({addr for addr, _, _ in funcs.values()} | {ENTRY}, decoded)
    guarded(decoded, funcs)
    asm = re.findall(r' asm sideeffect "([a-z.]+)', ir)
    require(inline == Counter(asm) and len(asm) == 10, "inline instruction mismatch")
    return ledger.finish()


def inspect(folder):
    build = json.loads((folder / "flight.json").read_bytes())
    original = json.loads((folder / "provenance.json").read_bytes())
    files = {k: (folder / k).read_bytes() for k in [*OUTPUTS, "linked.bc"]}
    require(build["link_trace"] == ["machine.o"] and build["sha256"] ==
            {k: digest(files[k]) for k in OUTPUTS}, "unrecognized outputs")
    inputs = {str(p.relative_to(ROOT)) for p in (ROOT / "firmware/firstlight-machine").glob("*.blood")}
    inputs.update("firmware/flight/" + name for name in ("main.blood", "package.blood", "reset.blood", "ram.ld"))
    inputs.update(("firmware/firstlight-machine/target.ll", "firmware/supervised/control.ll",
                   "tooling/build-firstlight.py", "tooling/build-standalone.py", "tooling/build_relay.py"))
    require(original["inputs"] == {name: digest((ROOT / name).read_bytes()) for name in inputs},
            "unrecognized source")
    inputs.update(("docs/firstlight/duet-confirmed.json", "tooling/build_flight.py"))
    require(build["inputs"] == {name: digest((ROOT / name).read_bytes()) for name in inputs} and
            all(build[k] == original[k] for k in original if k not in ("scope", "inputs")),
            "changed Flight manifest")
    require(build["target"] == {
        "duet_elf": "7b08744233949eeda4e8098653706bf4c3b96a8a68ddbc0812b42433165f2aa8",
        "padded_payload": "7bf7b659f2a0c7dd594b0f690642e289db33c4a353bf66be85ec98c21ce7f032",
    }, "changed target")
    replay(folder, files)
    return {**build, "linked_bc": digest(files["linked.bc"]), "ledger": attribute(files)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = json.dumps(inspect(args.folder), indent=2) + "\n"
    if args.check:
        require(RECORD.read_text() == report, "wrong Flight ledger")
        print("Flight: matched fixed entry, LLVM replay, load ranges, guards and byte ledger.")
    else:
        print(report, end="")
