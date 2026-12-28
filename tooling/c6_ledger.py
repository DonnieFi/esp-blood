"""Account for the POC's file-backed code, including target-generated instructions."""
import argparse
import json
import re
from collections import Counter
from io import BytesIO
from pathlib import Path
from subprocess import check_output

from build_c6 import BUS, DOC, DRIVER, FEATURES, PINS, ROOT
from elf_ledger import Ledger, definitions, digest, functions, layout, require
from elftools.elf.elffile import ELFFile
from flight_ledger import sections
from network_ledger import FAIL, MMIO, SUPPORT, relocate_all

RECORD = DOC / "c6.json"
INPUTS = {
    "flight": ["reset.ll", "esp_app_main.ll", "trap.ll", "sram.ll"],
    "duet": ["reset.ll", "ether.ll", "trap.ll", "moves.ll", "globals.ll", "sram.ll", "failures.ll"],
}
# SHA-256 of .text from the two original ELFs, not of the new ELF containers.
TEXT = {"flight": "8ca58ca2874d6f36ca3dbd7f516b2b0fc197da5e53a4e88556563654bea1a94d",
        "duet": "d26d1e74fbeea930535eeee7478dc7d2fd81eca38223dfc483d9bc9799213b2b"}
LABELS = ["abi_entry", "park", "fault_park"]


def replay(out, profile, stem):
    """Reproduce the stock LLVM stages on either side of each Blood pass."""
    def match(name, *args):
        require(check_output(args, cwd=out) == (out / name).read_bytes(), "replay: "+name)

    inputs = INPUTS[profile]
    require(all(" asm " not in (out / s).read_text() for s in inputs), "inline assembly")
    match("linked.bc", "llvm-link", *inputs, "-o", "-")
    flags = ["-mtriple=riscv32-unknown-none-elf", "-mattr="+FEATURES, "-target-abi=ilp32", "-O2"]
    exports = "_start,esp_app_main,trap,stack,esp_mmio_read32,esp_mmio_write32"
    if profile == "duet":
        exports += ",memcpy,memset"
        flags.append("--riscv-min-jump-table-entries=65536")
    match("machine.ll", "opt", "-internalize-public-api-list="+exports,
          "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
          "linked.bc", "-S", "-o", "-")
    match("raw.mir", "llc", *flags, "-stop-after=finalize-isel", "machine.ll", "-o", "-")
    match("relaxed.mir", "llc", *flags, "-start-after=finalize-isel", "-stop-after=branch-relaxation",
          "selected.mir", "-o", "-")
    match("selected.o", "llc", *flags, "-start-after=branch-relaxation", "direct.mir", "-filetype=obj", "-o", "-")
    match("machine.o", "llvm-objcopy", *("--globalize-symbol="+s for s in LABELS), "selected.o", "-")
    match(stem+".elf", "ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
          "--fatal-warnings", "-T", "ram.ld", "machine.o", "-o", "-")
    for name, args in (("disassembly.txt", ["llvm-objdump", "-d"]), ("symbols.txt", ["llvm-nm", "-n", "-S"])):
        listing = check_output([*args, stem+".elf"], cwd=out).strip()+b"\n"
        require(listing == (out / name).read_bytes(), "listing drift: "+name)
    require(not check_output(["llvm-nm", "-u", stem+".elf"], cwd=out).strip(), "link import")


def assign(out, profile, pin):
    duet = profile == "duet"
    stem = "duet" if duet else "relay"
    replay(out, profile, stem)
    stock = [s for s in INPUTS[profile] if s not in {"reset.ll", "sram.ll", "failures.ll"}]
    for name in ("symbols.txt", "disassembly.txt", "_start.ll", *stock):
        require(digest((out / name).read_bytes()) == pin["sha256"][name], "baseline drift: "+name)
    ir, mir = ((out / f).read_text() for f in ("machine.ll", "direct.mir"))
    require("INLINEASM" not in mir and " asm " not in ir and
            not re.search(r"Pseudo(?:CALL|TAIL).*@rv_(?!read8|write8)", mir), "residual primitive")
    require(ir.count(" volatile ") == (5 if duet else 2) and
            mir.count("    FENCE_I\n") == (1 if duet else 2) and
            mir.count("JAL @esp_app_main,") == 1 and ir.count("call void @llvm.trap()") == (3 if duet else 0),
            "target operation count")
    obj, before, elf = [ELFFile(BytesIO((out / path).read_bytes()))
                        for path in ("machine.o", "selected.o", stem+".elf")]

    def allocated(file):
        return [(s.name, s["sh_flags"], s["sh_size"], s.data()) for s in file.iter_sections() if s["sh_flags"] & 2]

    require(allocated(before) == allocated(obj), "symbol export modified code/data")
    ledger = Ledger(elf, ("blood_std", "blood_sram", "blood_mir"))
    base = 0x40800000 if duet else 0x40860000
    code = ledger.parts[base]
    require(elf["e_entry"] == base and digest(code) == TEXT[profile], "different executable")
    loads = [(s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_memsz"], s.data())
             for s in elf.iter_segments(type="PT_LOAD")]
    expected = [(base, base, 5, len(code), code)]
    mapping = (out / (stem+".map")).read_text()
    if duet:
        ro = b"\xff"*10 + bytes(4)
        expected.extend([(0x4080c000, 0x4080c000, 4, 14, ro), (0x40810000, 0x40810000, 6, 0x42000, b"")])
        offsets = layout(mapping, {"machine.o": obj}, ledger)
        relocate_all(obj, elf, offsets, code, ro)
    else:
        expected.append((0x4086c000, 0x4086c000, 6, 16384, b""))
        sections(obj, elf, mapping, ledger, code)
    require(loads == expected, "load map")
    funcs = functions(elf)
    roots = set().union(*(definitions((out / name).read_text()) for name in INPUTS[profile]
                          if name not in ("sram.ll", "failures.ll")))
    support = SUPPORT if duet else MMIO
    require(funcs.keys() == definitions(ir) and not roots & support and
            funcs.keys()-roots == support, "unknown function origin")
    # Each instruction has the same encoded bits and location as the reference.
    # Attribute using the new input chain, not the old filenames or ELF size.
    rows = {int(m[1], 16): (bytes.fromhex(m[2])[::-1], m[3]) for m in re.finditer(
        r"^([0-9a-f]+):\s+([0-9a-f]{4,8})\s+(\S+)", (out / "disassembly.txt").read_text(), re.MULTILINE)}
    for name, (start, size, _) in funcs.items():
        pc = start
        while pc < start + size:
            word, op = rows[pc]
            pos = pc-base
            require(pc+len(word) <= start+size and code[pos:pos+len(word)] == word, "instruction mismatch")
            if op.startswith("csr") or op == "fence.i" or (name == "_start" and op == "jal"):
                owner = "blood_mir"  # named machine service -> LLVM instruction, not application logic
            elif name in FAIL or (name == "_start" and pos in (12, 16, 56 if duet else 32)):
                owner = "glue"       # compiler trap, vector address or stack materialization
            elif name in support or (duet and name == "_start" and pos == 46):
                owner = "blood_sram"
            else:
                owner = "blood_std" if name.startswith("blood$std.") else "blood_root"
            ledger.assign(pc, len(word), owner)
            pc += len(word)
    report = ledger.finish()
    old, new = pin["ledger"]["bytes"], report["bytes"]
    require(new["blood_mir"] == old["assembly"] and new["glue"]+new["blood_sram"] == old["glue"] and
            all(new[k] == old.get(k, 0) for k in ("blood_std", "blood_root", "alignment")) and
            not any(new[k] for k in ("assembly", "vendor", "unknown", "c_runtime")), "byte delta")
    outputs = [*INPUTS[profile], "_start.ll", "ram.ld", "linked.bc", "machine.ll", "raw.mir",
               "selected.mir", "relaxed.mir", "direct.mir", "selected.o", "machine.o",
               stem+".map", stem+".elf"]
    return {"inputs": INPUTS[profile], "reference_elf": pin["sha256"][stem+".elf"],
            "text": digest(code), "ledger": report,
            "sha256": {key: digest((out / key).read_bytes()) for key in outputs}}


def inspect(folder):
    require(json.loads((folder / "link-inputs.json").read_bytes()) == INPUTS, "IR inventory")
    require(all((folder / k / "sram.ll").read_bytes() == (folder / "sram.ll").read_bytes()
                for k in INPUTS), "inconsistent SRAM operations")
    files = [*sorted(DRIVER.glob("*.blood")), *sorted(BUS.glob("*.blood")), *PINS.values(),
             ROOT / "tooling/build_c6.py", Path(__file__).resolve()]
    results = {k: assign(folder / k, k, json.loads(p.read_bytes())) for k, p in PINS.items()}
    totals = Counter()
    for item in results.values():
        totals.update(item["ledger"]["bytes"])
    return {"scope": "Flight and Duet POC only; host selector, ROM and vendor radio excluded",
            "inputs": {str(f.relative_to(ROOT)): digest(f.read_bytes()) for f in files},
            "accessor_ir": digest((folder / "source.ll").read_bytes()),
            "profiles": results, "combined": dict(totals)}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--check", action="store_true")
    a = p.parse_args()
    data = inspect(a.folder)
    text = json.dumps(data, indent=2)+"\n"
    if a.check:
        require(text == RECORD.read_text(), "different C6 ledger")
        print(data["combined"])
    else:
        print(text, end="")
