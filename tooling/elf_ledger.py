"""Executable-byte ranges for the pinned C6 simulation builds, not a LOC estimate."""
import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
from itertools import groupby
import json
from pathlib import Path
import re
import subprocess
import sys

from elftools.elf.elffile import ELFFile

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs/firstlight/elf-ledger.json"
MODES = {"firstlight": ("firstlight",), "standalone": ("reference", "guard", "claim", "timer"),
         "supervised": ("cpu", "clock", "watch", "pins", "tx", "pace", "session")}
KINDS = ("blood_root", "glue", "assembly", "c_runtime", "vendor", "unknown", "alignment")
MMIO = {"esp_mmio_read32", "esp_mmio_write32"}
BASE = 0x40800000


def require(match, reason):
    if not match:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


class Ledger:
    """Every byte in the file-backed executable spans has exactly one owner."""
    def __init__(self, elf, extra=()):
        self.kinds = KINDS + extra
        require(elf.elfclass == 32 and elf.little_endian and elf["e_machine"] == "EM_RISCV"
                and elf["e_type"] == "ET_EXEC", "not a linked RV32 ELF")
        self.parts = {}
        for seg in elf.iter_segments(type="PT_LOAD"):
            if not seg["p_flags"] & 1:
                continue
            addr, size = seg["p_vaddr"], seg["p_filesz"]
            require(size == seg["p_memsz"] and 0 < size <= 1 << 24 and addr + size <= 1 << 32,
                    "unsupported executable span")
            require(all(addr + size <= a or a + len(data) <= addr for a, data in self.parts.items()),
                    "overlapping executable spans")
            self.parts[addr] = bytes(seg.data())
            require(len(self.parts[addr]) == size, "truncated executable")
        require(self.parts and any(a <= elf["e_entry"] < a + len(b) for a, b in self.parts.items()),
                "invalid entry")
        self.marks = {a: [None] * len(b) for a, b in self.parts.items()}

    def assign(self, addr, size, kind):
        require(kind in self.kinds and size > 0, "invalid attribution")
        for start, marks in self.marks.items():
            i = addr - start
            if 0 <= i <= len(marks) - size:
                require(not any(marks[i:i + size]), "double attribution")
                marks[i:i + size] = [kind] * size
                return
        raise ValueError("outside executable bytes")

    def finish(self):
        ranges, totals = [], Counter(dict.fromkeys(self.kinds, 0))
        for start, marks in sorted(self.marks.items()):
            addr = start
            for kind, run in groupby(marks):
                require(kind is not None, "incomplete attribution")
                count = sum(1 for _ in run)
                ranges.append([hex(addr), count, kind])
                totals[kind] += count
                addr += count
        return {"rx": sum(totals.values()), "bytes": dict(totals), "ranges": ranges}


def functions(elf):
    result = {}
    for sym in elf.get_section_by_name(".symtab").iter_symbols():
        if sym["st_info"]["type"] == "STT_FUNC" and sym["st_size"]:
            require(sym.name not in result, "duplicate function")
            result[sym.name] = (sym["st_value"], sym["st_size"], elf.get_section(sym["st_shndx"]).name)
    return result


def definitions(ir):
    return set(re.findall(r'^define .*?@"?([^"( ]+)"?\(', ir, flags=re.M))


def layout(mapping, objects, ledger):
    """Associate actual input sections, rejecting gaps except vector alignment."""
    sections = {}
    for name, obj in objects.items():
        require(obj["e_type"] == "ET_REL", "not a relocatable input")
        for sec in obj.iter_sections():
            if sec["sh_flags"] & 4 and sec["sh_size"]:
                sections[name, sec.name] = sec
    parts = {}
    end = BASE
    for line in mapping.splitlines():
        m = re.fullmatch(r"(\w+)\s+(\w+)\s+(\w+)\s+(\d+)\s+(\S+):\((\S+)\)", line)
        if not m:
            continue
        addr, physical, size = (int(m[i], 16) for i in (1, 2, 3))
        if not size or addr >= BASE + 0xC000:
            continue
        key = m[5], m[6]
        require(key in sections and key not in parts, "unknown or repeated contribution")
        sec = sections[key]
        align = sec["sh_addralign"]
        require(addr == physical == (end + align - 1) // align * align and int(m[4]) == align
                and size == sec["sh_size"], "section placement")
        if addr != end:
            require(sec.name == ".iram1.text" and align == 256 and
                    ledger.parts[BASE][end-BASE:addr-BASE] == bytes(addr-end), "non-alignment gap")
            ledger.assign(end, addr - end, "alignment")
        parts[key] = addr
        end = addr + size
    require(parts.keys() == sections.keys() and end == BASE + len(ledger.parts[BASE]), "map coverage")
    return parts


def relocate(buf, offset, pc, k, sym, target):
    """Apply just the six relocation shapes emitted with relaxation disabled."""
    def insert(off, opcode, mask, value):
        word = int.from_bytes(buf[off:off+4], "little")
        require(off + 4 <= len(buf) and word & 127 == opcode and not word & mask, "relocation opcode")
        buf[off:off+4] = (word | (value & mask)).to_bytes(4, "little")

    delta = target - pc
    if k == 17:  # JAL
        require(-(1 << 20) <= delta < 1 << 20 and not delta % 2, "JAL range")
        field = ((delta & 0x100000) << 11 | (delta & 0x7FE) << 20 |
                 (delta & 0x800) << 9 | (delta & 0xFF000))
        insert(offset, 0x6F, 0xFFFFF000, field)
    elif k == 19:  # CALL_PLT: PC-relative AUIPC; JALR
        insert(offset, 0x17, 0xFFFFF000, delta + 0x800)
        insert(offset + 4, 0x67, 0xFFF00000, delta << 20)
    elif k == 23 and sym == "__stack_top":
        insert(offset, 0x17, 0xFFFFF000, delta + 0x800)
    elif k == 24 and sym == ".Lpcrel_hi0" and target == pc - 4:
        insert(offset, 0x13, 0xFFF00000, (BASE + 65536 - target) << 20)
    elif k == 26 and sym == "trap":
        insert(offset, 0x37, 0xFFFFF000, target + 0x800)
    elif k == 27 and sym == "trap":
        insert(offset, 0x13, 0xFFF00000, target << 20)
    else:
        raise ValueError("unknown relocation")


def transfers(starts, decoded):
    """Check direct destinations and the only non-return indirect call form."""
    halves = set()
    for pc, (word, op, operands) in decoded.items():
        bits = int.from_bytes(word, "little")
        if op in ("jr", "jalr"):
            previous = pc - 4
            require(previous in decoded and decoded[previous][1] == "auipc", "indirect transfer")
            upper = int.from_bytes(decoded[previous][0], "little")
            require((bits & 0x707F) == 0x67 and (upper & 127) == 0x17 and
                    ((bits >> 15) & 31) == ((upper >> 7) & 31) != 0, "mismatched pair")
            low = (bits >> 20) - (4096 if bits >> 31 else 0)
            dest = (previous + (upper & 0xFFFFF000) + low) & 0xFFFFFFFE
            require(dest in starts, "not a function target")
            halves.add(pc)
        elif op == "ret":
            require(bits in (0x8082, 0x8067), "unexpected return")
    destinations = decoded.keys() - halves
    for _, (_, op, operands) in decoded.items():
        require(op not in ("unimp", "<unknown>", "mret", "ecall", "ebreak"), "unmodeled instruction")
        if op.startswith("b") or op in ("j", "jal"):
            match = re.search(r"\b0x([0-9a-f]+)\b", operands)
            require(match and int(match[1], 16) in destinations, "bad direct destination")


def sites(objects, parts, linked, elf):
    """Reconstruct every relocated section before comparing with loaded bytes."""
    glue, calls = set(), set()
    for name, obj in objects.items():
        for sec in obj.iter_sections():
            key = name, sec.name
            if key not in parts:
                continue
            start = parts[key]
            compare = bytearray(sec.data())
            final = linked[start-BASE:start-BASE + len(compare)]
            rel = obj.get_section_by_name(".rela" + sec.name)
            if rel:
                table = obj.get_section(rel["sh_link"])
                for item in rel.iter_relocations():
                    kind, off = item["r_info_type"], item["r_offset"]
                    sym = table.get_symbol(item["r_info_sym"]).name
                    dest, = elf.get_section_by_name(".symtab").get_symbol_by_name(sym)
                    require(item["r_addend"] == 0, "unexpected relocation addend")
                    if sym == "__stack_top":
                        require(dest["st_value"] == BASE + 65536, "unexpected stack top")
                    relocate(compare, off, start + off, kind, sym, dest["st_value"])
                    if sym == "trap":
                        require(kind in (26, 27), "not a vector address")
                        glue.add(start + off)
                    if sym == "esp_app_main" and kind == 17:
                        calls.add(start + off)
            require(compare == final, "input section bytes changed")
    return glue, calls


def attribute(root, files, trace):
    original = root == "firstlight"
    expected = ["entry.o", "app.o"] if original else ["machine.o"]
    require(trace == expected, "unexpected linker input")
    elf = ELFFile(BytesIO(files[root + ".elf"]))
    ledger = Ledger(elf)
    require(list(ledger.parts) == [BASE] and elf["e_entry"] == BASE, "unexpected executable layout")
    code = ledger.parts[BASE]
    text = elf.get_section_by_name(".text")
    require(text["sh_addr"] == BASE and text.data() == code, "RX/section disagreement")
    objects = {name: ELFFile(BytesIO(files[name])) for name in expected}
    parts = layout(files[root + ".map"].decode(), objects, ledger)
    glue, calls = sites(objects, parts, code, elf)
    require(len(glue) == {"firstlight": 0, "standalone": 2, "supervised": 4}[root]
            and len(calls) == int(not original), "target relocation coverage")

    ir_name = "firstlight.ll" if original else "machine.ll"
    ir = files[ir_name].decode()
    inputs = [v.decode() for k, v in files.items() if k.endswith(".ll") and k != ir_name]
    require(inputs and all(" asm " not in p for p in inputs), "unexpected assembly in lowered roots")
    sources = set.union(*(definitions(p) for p in inputs))
    linked = functions(elf)
    generated = definitions(ir)
    require(generated - sources == (set() if original else MMIO), "untraced optimized function")
    names = {}
    for name, obj in objects.items():
        for symbol, (off, size, section) in functions(obj).items():
            addr = parts[name, section] + off
            require(symbol not in names and linked[symbol] == (addr, size, ".text"), "symbol layout")
            names[symbol] = name
    require(names.keys() == linked.keys() and generated == {s for s in names if names[s] != "entry.o"},
            "ELF/IR disagreement")

    instructions = {}
    for m in re.finditer(r"^([0-9a-f]+):\s+([0-9a-f]{4,8})\s+(\S+)(.*)", files["disassembly.txt"].decode(), re.M):
        addr = int(m[1], 16)
        require(addr not in instructions, "repeated instruction")
        instructions[addr] = bytes.fromhex(m[2])[::-1], m[3], m[4]

    # These tiny intrinsics survive optimization inside multiple Blood roots.
    # Match the specific encodings, not whole functions with mixed provenance.
    inline, stack, decoded = Counter(), set(), {}
    for sym, (start, length, _) in linked.items():
        addr = start
        while addr < start + length:
            require(addr in instructions, "missing instruction")
            decoded[addr] = instructions[addr]
            word, op, _ = decoded[addr]
            n = 4 if word[0] & 3 == 3 else 2
            require(n == len(word) and addr + n <= start + length
                    and code[addr-BASE:addr-BASE+n] == word, "instruction bytes or width")
            if names[sym] == "entry.o":
                kind = "assembly"
            elif (original and sym == "esp_app_main") or sym in MMIO or addr in glue:
                kind = "glue"
            elif sym == "_start" and int.from_bytes(word, "little") == 0x40810137:
                kind = "glue"  # materialize SP via llvm.write_register
                stack.add(addr)
            elif op.startswith("csr") or op == "fence.i" or addr in calls:
                require(n == 4, "unexpected inline width")
                inline[op] += 1
                kind = "assembly"
            else:
                require(sym in sources, "missing source")
                kind = "blood_root"
            ledger.assign(addr, n, kind)
            addr += n
    transfers({f[0] for f in linked.values()}, decoded)
    asm = re.findall(r' asm sideeffect "([a-z.]+)', ir)
    require(inline == Counter(asm) and len(asm) == {"firstlight": 0, "standalone": 7, "supervised": 13}[root]
            and len(stack) == int(not original), "inline/IR disagreement")
    return ledger.finish()


def replay(root, folder, files, link):
    """Recreate optimization, target lowering and linking, comparing exact bytes."""
    original = root == "firstlight"
    ir, obj = ("firstlight.ll", "app.o") if original else ("machine.ll", "machine.o")
    flags = "-mattr=+m,+a,+c,+zicsr,+zifencei"
    abi = ROOT / "firmware/firstlight-abi"
    require(link == (["entry.o", "app.o"] if original else ["machine.o"]), "link trace")
    inputs = [n for n in files if n.endswith(".ll") and n != ir]
    require(all(re.fullmatch(r"[a-z0-9_][a-z0-9_-]*\.ll", n) for n in inputs), "IR filename")
    exports = ["esp_app_main"]
    if not original:
        exports = ["_start", "esp_app_main", "trap", "stack", *sorted(MMIO)]
        inputs.append(ROOT / "firmware/firstlight-machine/target.ll")
    if root == "supervised":
        inputs.append(ROOT / "firmware/supervised/control.ll")

    def match(target, *cmd):
        actual = subprocess.check_output([*cmd, "-o", "-"], cwd=folder)
        expected = (folder / target).read_bytes() if target == "linked.bc" else files[target]
        require(actual == expected, "failed reconstruction: " + target)

    match("linked.bc", "llvm-link", *inputs)
    match(ir, "opt", "-internalize-public-api-list=" + ",".join(exports),
          "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify", "linked.bc", "-S")
    match(obj, "llc", "-mtriple=riscv32-unknown-none-elf", flags, "-target-abi=ilp32", "-O2",
          "-filetype=obj", ir)
    if original:
        match("entry.o", "llvm-mc", "-triple=riscv32-unknown-none-elf", flags,
              "-filetype=obj", abi / "entry.s")
    match(root + ".elf", "ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
          "--fatal-warnings", "-T", abi / "ram.ld", *link)


def read(root, mode, folder):
    raw = (folder / "provenance.json").read_bytes()
    proof = json.loads(raw)
    require(proof.get("probe", proof.get("boot_mode", "firstlight")) == mode, "wrong variant")
    files = {}
    for label, base in (("inputs", ROOT), ("sha256", folder)):
        for name, expected in proof[label].items():
            path = (base / name).resolve()
            require(path.is_relative_to(base) and (label == "inputs" or path.parent == base),
                    "unexpected manifest path")
            data = path.read_bytes()
            require(digest(data) == expected, "changed " + name)
            if label == "sha256":
                files[name] = data
    replay(root, folder, files, proof["link_trace"])
    listing = subprocess.check_output(["llvm-objdump", "-d", root + ".elf"], cwd=folder)
    require(listing.strip() == files["disassembly.txt"].strip(), "disassembly mismatch")
    return {"variant": mode, "elf_sha256": digest(files[root + ".elf"]), "manifest_sha256": digest(raw),
            **attribute(root, files, proof["link_trace"])}


def report(tag, upstream=None):
    require(re.fullmatch(r"[a-z0-9]+", tag), "invalid tag")
    rows = []
    for root, variants in MODES.items():
        for mode in variants:
            name = f"{root}-{tag}-{mode}"
            if upstream is not None:
                args = []
                if root == "supervised":
                    args = ["--probe", mode]
                elif root == "standalone" and mode != "reference":
                    args = [f"--{mode}-boot"]
                subprocess.run([sys.executable, ROOT / f"tooling/build-{root}.py",
                                upstream, "--name", name, *args], check=True, stdout=sys.stderr)
            rows.append(read(root, mode, ROOT / ".local" / name))
    return {"range_format": ["address", "length", "category"], "images": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", help="lowercase alphanumeric name under .local")
    parser.add_argument("--build", type=Path, metavar="BLOOD_ESP", help="first build all into fresh directories")
    parser.add_argument("--check", action="store_true", help="compare with checked-in ledger")
    args = parser.parse_args()
    data = json.dumps(report(args.tag, args.build), indent=2) + "\n"
    if args.check:
        require(data == REPORT.read_text(), "different First Light ledger")
        print("Matched all standalone First Light RX ranges and build identities.")
    else:
        print(data, end="")
