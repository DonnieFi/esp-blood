"""Reconstruct the fixed high-SRAM relay and classify every executable byte."""
import argparse
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import re
from subprocess import check_output

from elftools.elf.elffile import ELFFile

from elf_ledger import (Ledger, MMIO, ROOT, definitions, digest, functions,
                        relocate, require, transfers)

BASE, NEXT = 0x40820000, 0x40800000
MANIFEST = ROOT / "docs/firstlight/relay.json"
LOWERED = ["_start.ll", "esp_app_main.ll", "trap.ll"]
OUTPUTS = [*LOWERED, "machine.ll", "machine.o", "symbols.txt", "relay.map",
           "disassembly.txt", "relay.elf"]


def replay(folder, files):
    def run(*cmd):
        return check_output(cmd, cwd=folder)

    generated = run("llvm-link", *LOWERED, ROOT / "firmware/firstlight-machine/target.ll",
                    ROOT / "firmware/supervised/control.ll", "-o", "-")
    require(generated == (folder / "linked.bc").read_bytes(), "IR link drift")
    exports = ["_start", "esp_app_main", "trap", "stack", *sorted(MMIO)]
    require(run("opt", "-internalize-public-api-list=" + ",".join(exports),
                "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
                "linked.bc", "-S", "-o", "-") == files["machine.ll"], "optimizer drift")
    require(run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=+m,+a,+c,+zicsr,+zifencei",
                "-target-abi=ilp32", "-O2", "-filetype=obj", "machine.ll",
                "-o", "-") == files["machine.o"], "object drift")
    require(run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined", "--fatal-warnings",
                "-T", ROOT / "firmware/relay/ram.ld", "machine.o", "-o", "-")
            == files["relay.elf"], "link drift")
    require(run("llvm-objdump", "-d", "relay.elf").strip() == files["disassembly.txt"].strip()
            and run("llvm-nm", "-n", "-S", "relay.elf").strip() == files["symbols.txt"].strip(),
            "tool output drift")


def sections(obj, elf, mapping, ledger):
    """Only the four executable object contributions and a zero vector-alignment gap."""
    order = [".text.start", ".text", ".flash.text", ".iram1.text"]
    require(obj["e_type"] == "ET_REL" and
            {s.name for s in obj.iter_sections() if s["sh_flags"] & 4 and s["sh_size"]} == set(order),
            "unexpected executable section")
    rows = re.findall(r"(?m)^([a-f0-9]+)\s+([a-f0-9]+)\s+([a-f0-9]+)\s+(\d+)\s+(\S+):\((\S+)\)$",
                      mapping)
    require([row[-2:] for row in rows] == [("machine.o", sec) for sec in order+[".stack"]],
            "link contributions")
    absolute, = elf.get_section_by_name(".symtab").get_symbol_by_name("firstlight_start")
    require(absolute["st_shndx"] == "SHN_ABS" and absolute["st_value"] == NEXT, "payload target")
    offsets = {}
    code, end = ledger.parts[BASE], BASE
    for addr, pa, size, alignment, name, section in rows:
        a, size, alignment = int(addr, 16), int(size, 16), int(alignment)
        part = obj.get_section_by_name(section)
        require(a == int(pa, 16) and part["sh_size"] == size and
                alignment == part["sh_addralign"], "wrong contribution")
        if section == ".stack":
            require((a, size, alignment) == (BASE+0xc000, 16384, 16), "stack")
            continue
        require(a == (end+alignment-1)//alignment*alignment, "placement")
        if a != end:
            require(section == ".iram1.text" and alignment == 256
                    and code[end-BASE:a-BASE] == bytes(a-end), "vector fill")
            ledger.assign(end, a-end, "alignment")
        offsets[section] = a
        end = a + size
        data = bytearray(part.data())
        rel = obj.get_section_by_name(".rela" + section)
        if rel:
            table = obj.get_section(rel["sh_link"])
            for r in rel.iter_relocations():
                sym = table.get_symbol(r["r_info_sym"]).name
                target, = elf.get_section_by_name(".symtab").get_symbol_by_name(sym)
                kind, off = r["r_info_type"], r["r_offset"]
                require(r["r_addend"] == 0 and kind in (17, 19, 26, 27), "unexpected relocation")
                relocate(data, off, a+off, kind, sym, target["st_value"])
        require(data == code[a-BASE:end-BASE], "relocation replay")
    require(end == BASE+len(code), "unaccounted executable tail")
    for name, (offset, size, section) in functions(obj).items():
        require(functions(elf)[name] == (offsets[section]+offset, size, ".text"), "function placement")


def handoff(rows, funcs):
    """Call/branch check on the pinned RV32 decode, not a general control-flow proof."""
    start, size, _ = funcs["esp_app_main"]
    edges, outside = {}, []
    for pc, (word, op, operands) in rows.items():
        following = pc + len(word)
        successors = [] if op in ("ret", "j") else [following]
        if op in ("jalr", "jr"):
            high = int.from_bytes(rows[pc-4][0], "little") & 0xfffff000
            low = int.from_bytes(word, "little", signed=True) >> 20
            target = (pc-4 + high + low) & 0xfffffffe
            if target == NEXT:
                outside.append(pc)
        elif op.startswith("b") or op in ("j", "jal"):
            target = int(re.search(r"\b0x([0-9a-f]+)\b", operands)[1], 16)
            require(target not in (BASE+0x140, BASE+0x144), "branch into handoff")
            if op != "jal":
                # Unsigned less-than zero is never true.
                if not (op == "bltu" and ", zero," in operands):
                    successors.append(target)
        if start <= pc < start+size:
            edges[pc] = successors
    require(outside == [BASE+0x144], "non-unique payload call")

    def reached(exclude=None):
        todo, seen = [start], set()
        while todo:
            pc = todo.pop()
            if pc != exclude and pc not in seen:
                require(pc in edges, "escape from transfer policy")
                seen.add(pc)
                todo.extend(edges[pc])
        return BASE+0x144 in seen

    # Treat calls as returning. Keep both paths through unknown predicates.
    # Checkpoints: first layout, first CRC, comparison, second CRC, final
    # layout and instruction synchronization. The runtime tests count the
    # actual data accesses; this check cannot establish iteration counts.
    require(reached(), "unreachable transfer")
    for offset, expected in ((0x54, "beqz"), (0x9a, "bne"), (0x106, "bne"),
                             (0x128, "bne"), (0x13a, "beqz"), (0x13c, "fence.i")):
        pc = BASE+offset
        require(rows[pc][1] == expected and not reached(pc), "missing transfer guard")
        if expected != "fence.i":
            require(edges[pc][-1] in (BASE+0x14a, BASE+0x14c), "wrong failure edge")


def attribute(files):
    elf = ELFFile(BytesIO(files["relay.elf"]))
    obj = ELFFile(BytesIO(files["machine.o"]))
    ledger = Ledger(elf)
    code = ledger.parts[BASE]
    require(elf["e_entry"] == BASE and elf.get_section_by_name(".text").data() == code
            and len(code) <= 4096, "relay extent")
    loads = [(s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_memsz"], s.data())
             for s in elf.iter_segments(type="PT_LOAD")]
    require(loads == [(BASE, BASE, 5, len(code), code),
                      (BASE+0xc000, BASE+0xc000, 6, 16384, b"")], "relay loads")
    sections(obj, elf, files["relay.map"].decode(), ledger)

    roots = [files[n].decode() for n in LOWERED]
    require(all(" asm " not in ir for ir in roots), "unexpected root assembly")
    source = set.union(*(definitions(ir) for ir in roots))
    ir = files["machine.ll"].decode()
    funcs = functions(elf)
    require(source | MMIO == definitions(ir) == funcs.keys() == functions(obj).keys()
            and not source & MMIO and ir.count(" volatile ") == 2, "untraced helper")
    require(funcs["_start"][:2] == (BASE, 44) and funcs["trap"][:2] == (BASE+0x300, 14)
            and funcs["esp_app_main"][0] == BASE+52, "entry or trap")
    rows = {}
    for match in re.finditer(r"^([0-9a-f]+):\s+([0-9a-f]{4,8})\s+(\S+)(.*)",
                             files["disassembly.txt"].decode(), re.M):
        pc = int(match[1], 16)
        require(pc not in rows, "duplicate instruction")
        rows[pc] = bytes.fromhex(match[2])[::-1], match[3], match[4]

    # Check the exact reset prefix, SRAM primitives, fixed call site and trap.
    for offset, pattern in (
        (0, "30047073 30401073 0000100f 40820537 30050513 30551073 305025f3 "
            "00a59763 40830137 010000ef a001 a001 4108 8082 c10c 8082"),
        (0x13c, "0000100f fffe0097 ec0080e7 a001"),
        (0x300, "342022f3 34102373 343023f3 a001"),
    ):
        words = b"".join(bytes.fromhex(w)[::-1] for w in pattern.split())
        require(code[offset:offset+len(words)] == words, "critical instruction drift")

    decoded, inline = {}, Counter()
    for name, (a, size, _) in funcs.items():
        pc = a
        while pc < a+size:
            word, op, operands = rows[pc]
            n = 4 if word[0] & 3 == 3 else 2
            require(n == len(word) and pc+n <= a+size and code[pc-BASE:pc-BASE+n] == word,
                    "bad instruction encoding")
            require(not re.search(r"\b(gp|tp|wfi)\b", op+operands), "runtime dependency")
            if op.startswith("csr") or op == "fence.i" or pc == BASE+36:
                kind = "assembly"
                inline[op] += 1
            elif name in MMIO or pc in (BASE+12, BASE+16, BASE+32):
                kind = "glue"
            else:
                require(name in source, "unattributed function")
                kind = "blood_root"
            ledger.assign(pc, n, kind)
            decoded[pc] = rows[pc]
            pc += n
    transfers({addr for addr, _, _ in funcs.values()} | {NEXT}, decoded)
    handoff(decoded, funcs)
    asm = re.findall(r' asm sideeffect "([a-z.]+)', ir)
    require(inline == Counter(asm) and len(asm) == 10, "inline instruction disagreement")
    return ledger.finish()


def inspect(folder):
    raw = (folder / "provenance.json").read_bytes()
    manifest = json.loads(raw)
    require(manifest["link_trace"] == ["machine.o"] and set(manifest["sha256"]) == set(OUTPUTS),
            "build inventory")
    expected = [*(ROOT / "firmware/relay").glob("*.blood"), ROOT / "firmware/relay/ram.ld",
                *(ROOT / "firmware/firstlight-machine").glob("*.blood"),
                ROOT / "firmware/firstlight-machine/target.ll", ROOT / "firmware/supervised/control.ll",
                ROOT / "tooling/build-firstlight.py", ROOT / "tooling/build-standalone.py",
                ROOT / "tooling/build_relay.py"]
    require(manifest["inputs"].keys() == {str(p.relative_to(ROOT)) for p in expected},
            "source inventory")
    for name, sha in manifest["inputs"].items():
        path = (ROOT / name).resolve()
        require(path.is_relative_to(ROOT) and digest(path.read_bytes()) == sha, "build input drift")
    files = {name: (folder / name).read_bytes() for name in OUTPUTS}
    require(all(digest(files[n]) == manifest["sha256"][n] for n in files), "build output drift")
    replay(folder, files)
    return {"variant": "relay", "elf_sha256": digest(files["relay.elf"]),
            "manifest_sha256": digest(raw), **attribute(files)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    actual = json.dumps(inspect(args.folder), indent=2) + "\n"
    if args.check:
        require(actual == MANIFEST.read_text(), "unreviewed relay proof")
        print("Relay: exact ELF, manifest, replay and byte ledger.")
    else:
        print(actual, end="")
