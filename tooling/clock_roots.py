"""Build and verify the offline Blood clock with a machine-interrupt ABI. No device."""
import argparse
import importlib.util
import json
import re
from io import BytesIO
from pathlib import Path
from shutil import copyfile

import build_c6roots as roots
from build_air import FEATURES, REV, ROOT, run
from elf_ledger import BASE, Ledger, digest, functions, layout, require, sites
from elftools.elf.elffile import ELFFile

SOURCE = ROOT / "runtime/clock-rv32"
PIN = SOURCE / "ledger.json"
ABI = ROOT / "firmware/firstlight-abi/ram.ld"
INPUTS = ["reset.ll", "esp_app_main.ll", "cycle.ll", "irq.ll"]
FLAGS = ["-mtriple=riscv32-unknown-none-elf", "-mattr="+FEATURES, "-target-abi=ilp32", "-O2"]
EXPORTS = "_start,esp_app_main,stack,trap,cycle_hi,cycle_lo"


def one(pattern, replacement, ir):
    adapted, n = re.subn(pattern, replacement, ir, flags=re.MULTILINE)
    require(n == 1, "missing or duplicate ABI site: "+pattern)
    return adapted


def interrupt(ir):
    # Bind the explicit terminal resume() to LLVM's machine interrupt ABI.
    # No generated body: this must be the only exit, not a regular function call.
    require(ir.count("@__blood_c6_resume") == 2 and ir.count("  ret ") == 1, "unexpected interrupt exits")
    ir = one(r'^define hidden fastcc i8 @blood\$irq_irq\.main\$[0-9a-f]{32}\(\) [^{\n]*\{',
             'define dso_local void @trap() minsize noinline nounwind "interrupt"="machine" '
             'section ".iram1.text" align 256 {', ir)
    ir = one(r"^declare void @__blood_c6_resume\(\) nounwind\n", "", ir)
    return one(r"^  call void \(\) @__blood_c6_resume\(\)\n  ret i8 0\n^}", "  ret void\n}", ir)


def counters(ir):
    # Discard only the frontend reachability root. Keep the reads at real call
    # boundaries: a tail call would leave no local return site for the selector.
    ir = one(r"(?s:^define [^\n]*@blood\$clockcounter_clockcounter\.main\$[0-9a-f]{32}\(\) [^\n]*\n.*?^}\n)",
             "", ir)
    for name in ("cycle_hi", "cycle_lo"):
        ir = one(r"^define (?:hidden|internal) fastcc noundef i32 @blood\$clockcounter_clockcounter\."
                 + name + r"\$[0-9a-f]{32}\(\) [^{\n]*\{",
                 "define dso_local i32 @"+name+'() minsize noinline nounwind "disable-tail-calls"="true" '
                 'section ".text.cycle" align 2 {', ir)
    return ir


def lower(rt, out, selector):
    spec = importlib.util.spec_from_file_location("clock_lower", ROOT / "tooling/build-standalone.py")
    front = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(front)
    front.MACHINE = SOURCE / "reset"
    front.compile_root(rt, out, "tickentry.main", "_start", ".text.start", 2)
    roots.select(selector, "reset", out / "_start.ll", out / "reset.ll")
    front.MACHINE = out / "app"
    front.MACHINE.mkdir()
    for name in ("main.blood", "package.blood"):
        copyfile(SOURCE.parent / name, front.MACHINE / name)
    front.compile_root(rt, out, "clockprobe.main", "esp_app_main", ".flash.text", 2)
    for name, module, bind in (("cycle", "clockcounter", counters), ("irq", "irq", interrupt)):
        ir, = roots.net["lower"](rt, SOURCE / name, module+".main", out / (name+"-ir"))
        (out / (name+"-raw.ll")).write_text(ir)
        bound = out / (name+"-abi.ll")
        bound.write_text(bind(ir))
        roots.select(selector, "ops", bound, out / (name+".ll"))
    copyfile(ABI, out / "ram.ld")


def link(out, selector):
    def go(*args):
        return run(*args, cwd=out)

    go("llvm-link", *INPUTS, "-o", "linked.bc")
    go("opt", "-internalize-public-api-list="+EXPORTS,
       "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
       "linked.bc", "-S", "-o", "machine.ll")
    go("llc", *FLAGS, "-stop-after=finalize-isel", "machine.ll", "-o", "raw.mir")
    roots.select(selector, "early", out / "raw.mir", out / "selected.mir")
    go("llc", *FLAGS, "-start-after=finalize-isel", "-stop-after=branch-relaxation",
       "selected.mir", "-o", "relaxed.mir")
    roots.select(selector, "late", out / "relaxed.mir", out / "direct.mir")
    go("llc", *FLAGS, "-verify-machineinstrs", "-start-after=branch-relaxation",
       "direct.mir", "-filetype=obj", "-o", "selected.o")
    go("llvm-objcopy", "--redefine-sym=park=done", "--globalize-symbol=park",
       "--redefine-sym=fault_park=fault", "--globalize-symbol=fault_park", "selected.o", "machine.o")
    trace = go("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined", "--fatal-warnings",
               "--trace", "-T", "ram.ld", "-Map=clock.map", "machine.o", "-o", "clock.elf")
    require(trace == "machine.o" and not go("llvm-nm", "-u", "machine.o")
            and not go("llvm-nm", "-u", "clock.elf"), "unreviewed dependency")
    (out / "disassembly.txt").write_text(go("llvm-objdump", "-d", "clock.elf")+"\n")


def inspect(out):
    machine, mir = ((out / f).read_text() for f in ("machine.ll", "direct.mir"))
    require('"interrupt"="machine"' in machine and " asm " not in machine and "INLINEASM" not in mir
            and not re.search(r"Pseudo(?:CALL|TAIL).*@__(?:c6op|blood_c6)_", mir), "unexpected target lowering")
    raw, obj, elf = (ELFFile(BytesIO((out / file).read_bytes())) for file in ("selected.o", "machine.o", "clock.elf"))
    for sec in raw.iter_sections():
        if sec["sh_flags"] & 2:
            require(obj.get_section_by_name(sec.name).data() == sec.data(), "changed section after label export")
    require(elf.elfclass == 32 and elf.little_endian and elf["e_machine"] == "EM_RISCV"
            and elf["e_entry"] == BASE, "not the runtime RV32 entry")
    ledger = Ledger(elf, ("blood_reset", "blood_counter", "blood_irq", "blood_irq_abi"))
    code = ledger.parts[BASE]
    require(len(code) == 312 and code == elf.get_section_by_name(".text").data(), "unexpected text")
    loads = [(s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_memsz"], s.data())
             for s in elf.iter_segments(type="PT_LOAD")]
    require(loads == [(BASE, BASE, 5, len(code), code), (BASE+49152, BASE+49152, 6, 16384, b"")],
            "expected RX code and an empty RW stack")
    objects = {"machine.o": obj}
    parts = layout((out / "clock.map").read_text(), objects, ledger)
    require(sites(objects, parts, code, elf) == (set(), {BASE+30}), "wrong reset transfer")
    names = functions(elf)
    wait, = (n for n in names if n.startswith("blood$clockprobe_clockprobe.wait_cycles$"))
    sizes = {"_start": (0, 36), "esp_app_main": (36, 22), wait: (58, 132),
             "cycle_hi": (190, 6), "cycle_lo": (196, 6), "trap": (256, 56)}
    require({n: (a-BASE, size) for n, (a, size, _) in names.items()} == sizes, "function boundaries")
    # Check the actual CSR operands, both RETs, the M-mode return and fault loop
    # in linked little-endian text. The register tests are independent of this.
    words = {0: 0x40810137, 4: 0x40800537, 8: 0x10050513, 12: 0x30551073,
             16: 0x08000513, 20: 0x30452073, 26: 0x30052073, 190: 0xc8002573,
             196: 0xc0002573, 266: 0x34202573, 284: 0x30453073, 298: 0x30200073,
             302: 0x342022f3, 306: 0x34102373}
    for offset, word in words.items():
        require(code[offset:offset+4] == word.to_bytes(4, "little"), "CPU operand at "+hex(offset))
    for offset, half in ((24, 0x4521), (34, 0xa001), (194, 0x8082), (200, 0x8082), (310, 0xa001)):
        require(code[offset:offset+2] == half.to_bytes(2, "little"), "unexpected halfword")
    ledger.assign(BASE, 36, "blood_reset")
    ledger.assign(BASE+36, 154, "blood_root")
    ledger.assign(BASE+190, 12, "blood_counter")
    # LLVM's interrupt convention, not hand-written save or restore instructions.
    for start, width in ((256, 10), (288, 14)):
        ledger.assign(BASE+start, width, "blood_irq_abi")
    for start, width in ((266, 22), (302, 10)):
        ledger.assign(BASE+start, width, "blood_irq")
    return ledger.finish()


def build(upstream, tag):
    require(re.fullmatch(r"[a-z0-9]+", tag), "fresh lowercase alphanumeric tag required")
    out = ROOT / ".local" / ("tick-"+tag)
    require(not out.exists() and not out.is_symlink(), "choose a fresh output tag")
    pins = json.loads(roots.old.PINS["flight"].read_bytes())
    require(pins["blood-esp"] == REV and run("blood", "--version") == pins["blood"], "toolchain pin")
    require(all(v in run(k, "--version").splitlines() for k, v in pins["tools"].items()), "LLVM pin")
    rt = roots.base["load_retarget"](upstream)
    out.mkdir(parents=True)
    selector = out / "c6target"
    run("blood", "build", "c6target.main", "--release", "-o", selector, cwd=roots.TARGET)
    lower(rt, out, selector)
    link(out, selector)
    record = inspect(out)
    paths = [*SOURCE.rglob("*.blood"), *roots.TARGET.glob("*.blood"), SOURCE.parent / "main.blood",
             SOURCE.parent / "package.blood", ABI, ROOT / "tooling/build-standalone.py",
             ROOT / "tooling/build_c6roots.py", ROOT / "tooling/clock_roots.py"]
    artifacts = [*INPUTS, "_start.ll", "irq-raw.ll", "irq-abi.ll", "cycle-raw.ll", "cycle-abi.ll",
                 "ram.ld", "linked.bc", "machine.ll", "raw.mir", "selected.mir", "relaxed.mir",
                 "direct.mir", "selected.o", "machine.o", "clock.map", "clock.elf", "disassembly.txt"]
    return {"scope": "Offline machine-mode clock probe, not a hardware or radio result.",
            "blood": pins["blood"], "blood-esp": REV, "tools": pins["tools"], "ledger": record,
            "sources": {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in sorted(paths)},
            "sha256": {f: digest((out / f).read_bytes()) for f in artifacts}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("tag")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    proof = build(args.blood_esp.resolve(), args.tag)
    data = json.dumps(proof, indent=2)+"\n"
    if args.check:
        require(data == PIN.read_text(), "clock report mismatch")
        print("Clock RV32:", proof["ledger"]["bytes"])
    else:
        print(data, end="")
