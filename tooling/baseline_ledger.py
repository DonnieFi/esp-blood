"""Provenance for two pinned baselines: USB preflight and the original IDF second stage."""
import argparse
from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import re
from struct import unpack_from
import subprocess
import tempfile

from elftools.elf.elffile import ELFFile
from elf_ledger import ROOT, Ledger, definitions, digest, functions, require

USB = ROOT / ".local/preflight/upstream"
REPORT = ROOT / "docs/firstlight/baseline-ledger.json"
PINS = {
    "bluecheck.elf": "78d5f2acc121b7101c8198fb69327e1419dea771f72e2c8fd7144c1791492811",
    "bluecheck-4m.bin": "ec31b13346a1b67bf6be61411850f9b4eda3c6a207c1e6650158d37577ef275e",
    "start.S": "a77739ec8cc970ef946d752e538fc4119683d2306c22f16a6d80cf663e676d08",
    "esp_intrinsics.c": "87b6f8c80303ec0aa8414b4ca5cafad8b031878c2efe5f944214063fc842b49f",
    "esp32c6.ld": "ef6ab81ec0624ea1732379a7a536dc61e23f8d2370f9eb2d069078ab6b94fff8",
    "bootloader.elf": "1b2b70c527d5fc99369830a2acff30ec5c1ca696f7fab98e5b522d75ac921b7f",
    "bootloader.bin": "6720af6312e64cbccd35fbfff3c37ee774d3d3bc358dfc9be467e3cef95fdbd0",
    "bootloader.map": "dc66fee231c50afec5e35cfa03258601e7552e1fca337a49670607c2d89d463d",
}
IR = "a13f04d264cbad2016efdfb27bec5aa4d13481e80bb832c6eb17b34ba9ee0bc5"
REV = "39098ca5f6d9c5b92ae1b49b77b263cda110ee06"
FEATURES = "+32bit,+a,+c,+i,+m,+relax,+zaamo,+zalrsc,+zca,+zicsr,+zifencei,+zmmul"


def pinned(path):
    raw = path.read_bytes()
    require(digest(raw) == PINS[path.name], "unexpected baseline " + path.name)
    return raw


def reassemble(rt, ir, raw):
    # Recreate the two real linker inputs. The upstream working directory
    # is not retained and is not needed to reproduce this ELF.
    with tempfile.TemporaryDirectory(dir=ROOT / ".local") as directory:
        def build(*cmd):
            return subprocess.check_output(cmd, cwd=directory)

        (Path(directory) / "bluecheck.ll").write_bytes(ir)
        build("clang", "--target=riscv32-unknown-none-elf", "-march=rv32imac_zicsr_zifencei",
              "-mabi=ilp32", "-ffreestanding", "-nostdlib", "-c", rt / "start.S", "-o", "start.o")
        build("llc", "-mtriple=riscv32-unknown-none-elf", "-mcpu=generic-rv32", "-mattr=" + FEATURES,
              "-relocation-model=static", "-O3", "--function-sections", "--data-sections",
              "--filetype=obj", "--align-loops=4", "--align-all-functions=2",
              "--enable-post-misched=true", "bluecheck.ll", "-o", "bluecheck.o")
        trace = build("ld.lld", "--gc-sections", "-T", rt / "esp32c6.ld", "start.o", "bluecheck.o",
                      "-o", "check.elf", "-Map=check.map", "--trace")
        require(trace.splitlines() == [b"start.o", b"bluecheck.o"] and
                (Path(directory) / "check.elf").read_bytes() == raw, "USB relink")
        return (Path(directory) / "check.map").read_text()


def preflight(upstream):
    require(subprocess.check_output(["git", "-C", upstream, "rev-parse", "HEAD"]).decode().strip() == REV,
            "wrong upstream revision")
    rt = upstream.resolve() / "compiler/rt"
    c = pinned(rt / "esp_intrinsics.c").decode()
    pinned(rt / "start.S")
    pinned(rt / "esp32c6.ld")
    raw = pinned(USB / "bluecheck.elf")
    packed = pinned(USB.parent / "bluecheck-4m.bin")
    header, _, ir = (USB / "bluecheck_opt.ll").read_bytes().partition(b"\n")
    require(header.startswith(b"; ModuleID = ") and digest(ir) == IR, "USB optimized IR")
    mapping = reassemble(rt, ir, raw)
    elf = ELFFile(BytesIO(raw))
    book = Ledger(elf)
    start = [(int(m[1], 16), int(m[2], 16)) for m in re.finditer(
        r"^(\w+)\s+\w+\s+(\w+)\s+\d+\s+start\.o:\(\.iram1\.", mapping, flags=re.M)]
    require(start == [(0x40800000, 128), (0x40800080, 92), (0x408000DC, 28)], "startup object")
    for addr, n in start:
        book.assign(addr, n, "assembly")
    # Resolve C inline assembly separately, and do not credit Blood with
    # inlined C volatile accesses in the report() function.
    ir = ir.decode()
    report = ir.split("define internal fastcc void", 2)[2].split("\n}", 1)[0]
    require("bluecheck.report" in report and report.count(" volatile ") == 3 and
            all(n in c for n in ("esp_mmio_read32", "esp_mmio_write32")), "USB accesses")
    special = {
        0x420100EE: (0x6000F837, "unknown"), 0x4201011E: (0x6000F2B7, "unknown"),
        0x420100F2: (0x00482583, "c_runtime"), 0x42010142: (0x00B2A023, "c_runtime"),
        0x4201014E: (0x00A82223, "c_runtime"),
        0x40800222: (0x7E051073, "assembly"), 0x40800226: (0x7E151073, "assembly"),
        0x4080022A: (0x7E201073, "assembly"),
    }
    require(ir.count("asm sideeffect") == 1 and "csrw 0x7e2" in ir, "USB inline assembly")
    defs = definitions(ir)
    for sym, (lo, n, section) in functions(elf).items():
        if sym in ("_start", "_trap_handler"):
            continue
        require(sym in defs, "not in optimized IR")
        if sym == "esp_app_main":
            kind = "glue"
        elif sym.startswith("blood$bluecheck_bluecheck."):
            kind = "blood_root"
        else:
            require(sym in c and f"{sym})" in mapping, "untraced C routine")
            kind = "c_runtime"
        sec = elf.get_section_by_name(section)
        data = sec.data()
        cursor = lo
        for addr in sorted(a for a in special if lo <= a < lo + n):
            word, origin = special.pop(addr)
            require(unpack_from("<I", data, addr - sec["sh_addr"])[0] == word, "USB word")
            if addr > cursor:
                book.assign(cursor, addr - cursor, kind)
            book.assign(addr, 4, origin)
            cursor = addr + 4
        if cursor < lo + n:
            book.assign(cursor, lo + n - cursor, kind)
    require(not special, "unmatched USB instruction")
    for base, offset in ((0x42010020, 0x13E), (0x40800000, 0x14E)):
        require(book.parts[base][offset:offset+2] == bytes(2), "unexpected USB fill")
        book.assign(base + offset, 2, "alignment")
    return {"elf_sha256": digest(raw), "packed_bytes": len(packed), "packed_sha256": digest(packed),
            "ir_without_module_id_sha256": IR, **book.finish()}


def sdk_owners(elf, mapping, code):
    """Require non-overlapping C99 line intervals AND a matching SDK archive member."""
    owners, by_line = {}, {}
    for line in mapping.splitlines():
        m = re.search(r"\b(0x[0-9a-f]+)\s+(0x[0-9a-f]+)\s+esp-idf/\S+\.a\(([^()/ ]+\.c)\.obj\)\s*$", line)
        if m and int(m[1], 16) in code:
            for addr in range(int(m[1], 16), int(m[1], 16) + int(m[2], 16)):
                require(addr in code and addr not in owners, "overlapping archive input")
                owners[addr] = m[3]
    dwarf = elf.get_dwarf_info()
    for cu in dwarf.iter_CUs():
        attrs = cu.get_top_DIE().attributes
        require(attrs["DW_AT_language"].value == 0xC, "not DW_LANG_C99")
        unit = Path(attrs["DW_AT_name"].value.decode()).name
        prev = None
        for record in dwarf.line_program_for_CU(cu).get_entries():
            state = record.state
            if not state:
                continue
            if prev and prev.address:
                for addr in range(prev.address, state.address):
                    require(addr not in by_line, "overlapping line tables")
                    by_line[addr] = unit
            prev = None if state.end_sequence else state
    require(owners.keys() == code and all(by_line.get(a) == n for a, n in owners.items()),
            "C99 and archive ranges disagree")


def bootloader(build):
    folder = build / "bootloader"
    raw = pinned(folder / "bootloader.elf")
    packed = pinned(folder / "bootloader.bin")
    mapping = pinned(folder / "bootloader.map").decode()
    elf = ELFFile(BytesIO(raw))
    book = Ledger(elf, extra=("elf_only",))
    sections = {s["sh_addr"]: s.data() for s in elf.iter_sections() if s["sh_flags"] & 4 and s["sh_size"]}
    require({a: len(v) for a, v in sections.items()} == {0x4086B910: 3240, 0x4086E610: 12886},
            "SDK sections")
    # ELF segment one starts at file offset zero. The ESP image omits the
    # ELF headers and alignment before .iram.text. Do not call these code.
    book.assign(0x4086B000, 0x910, "elf_only")
    check_header = unpack_from("<I", packed, 4)[0]
    require(check_header == elf["e_entry"] and packed[1] == 3, "SDK entry")
    pos, loaded = 24, set()
    for _ in range(packed[1]):
        addr, size = unpack_from("<II", packed, pos)
        pos += 8
        if addr in sections:
            data = sections[addr]
            require(packed[pos:pos+size] == data + bytes(-len(data) % 4), "packed section")
            loaded.add(addr)
        pos += size
    require(loaded == sections.keys(), "SDK RX missing")
    end = 0x4086C5A8
    require(sections[0x4086B910][-16:] == bytes(16) and
            re.search(r"\*fill\*\s+0x4086c5a8\s+0x10\b", mapping), "loader tail fill")
    book.assign(end, 16, "alignment")
    code = {a+i for a, data in sections.items() for i in range(len(data))} - set(range(end, end+16))
    sdk_owners(elf, mapping, code)

    # Keep explicit assembly separate from its C translation unit. The
    # fault assertion emits three groups of five compressed unimp words.
    counts = Counter()
    for base, data in sections.items():
        i = 0
        while base + i in code:
            half = unpack_from("<H", data, i)[0]
            n = 4 if half & 3 == 3 else 2
            kind = "c_runtime"
            if n == 4 and half & 127 == 0x73:
                require((half >> 12) & 7, "not a CSR instruction")
                counts["csr"] += 1
                kind = "assembly"
            elif half == 0x9002:
                require(base + i == 0x40870264, "unexpected ebreak")
                counts["ebreak"] += 1
                kind = "assembly"
            elif not half:
                require(any(0 <= base + i - a < 10 for a in (0x4086C1FA, 0x4086C216, 0x4086C232)),
                        "unidentified zero word")
                counts["unimp"] += 1
                kind = "assembly"
            book.assign(base + i, n, kind)
            i += n
    require(counts == {"csr": 52, "ebreak": 1, "unimp": 15}, "inline assembly coverage")
    return {"elf_sha256": digest(raw), "map_sha256": PINS["bootloader.map"],
            "packed_bytes": len(packed), "packed_sha256": digest(packed), "section_bytes": len(code) + 16,
            **book.finish()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, help="pinned blood-esp; requires local USB build")
    parser.add_argument("--sdk", type=Path, help="pinned IDF_BUILD holding bootloader artifacts")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rows = {}
    if args.upstream:
        rows["preflight"] = preflight(args.upstream)
    if args.sdk:
        rows["second_stage"] = bootloader(args.sdk)
    if not rows:
        parser.error("select --upstream or --sdk or both")
    if args.check:
        expected = json.loads(REPORT.read_text())
        for label, row in rows.items():
            require(expected[label] == row, "baseline differs: " + label)
            print(label, row["rx"], row["bytes"])
    else:
        print(json.dumps(rows, indent=2))
