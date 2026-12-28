"""Compile just the high SRAM relay. Never package an ESP image or access a device."""
import argparse
import importlib.util
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "firmware/relay"
MACHINE = ROOT / "firmware/firstlight-machine"
SUPPORT = [MACHINE / "target.ll", ROOT / "firmware/supervised/control.ll"]
ELF = "relay.elf"
LINK = ["ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
        "--fatal-warnings", "--trace", "-T", SOURCE / "ram.ld", "-Map=relay.map",
        "machine.o", "-o", ELF]


def build(upstream, out):
    spec = importlib.util.spec_from_file_location("standalone", ROOT / "tooling/build-standalone.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    run, check, digest = b.run, b.check, b.digest
    rt = b.base["load_retarget"](upstream)
    reference = json.loads((ROOT / "docs/firstlight/provenance.json").read_text())
    check(run("blood", "--version") == reference["blood"], "wrong Blood build")
    tools = ("llvm-link", "opt", "llc", "llvm-nm", "ld.lld", "llvm-objdump")
    for tool in tools:
        check(reference["tools"][tool] in run(tool, "--version").splitlines(), f"wrong {tool}")
    out.mkdir(parents=True, exist_ok=False)
    trap = b.compile_root(rt, out, *b.ROOTS[2])
    b.MACHINE = SOURCE  # a private module instance; use the same Blood lowering
    roots = {
        "_start": b.compile_root(rt, out, "relay.reset.main", "_start", ".text.start", 2),
        "esp_app_main": b.compile_root(rt, out, "relay.main", "esp_app_main", ".flash.text", 2),
        "trap": trap,
    }
    inputs = [f"{s}.ll" for s in roots]
    run("llvm-link", *inputs, *SUPPORT, "-o", "linked.bc", cwd=out)
    exports = [*roots, "stack", *sorted(b.base["MMIO"])]
    run("opt", "-internalize-public-api-list=" + ",".join(exports),
        "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
        "linked.bc", "-S", "-o", "machine.ll", cwd=out)
    run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=" + b.FEATURES,
        "-target-abi=ilp32", "-O2", "-filetype=obj", "machine.ll",
        "-o", "machine.o", cwd=out)
    trace = run(*LINK, cwd=out)
    check(trace == "machine.o" and not run("llvm-nm", "-u", ELF, cwd=out), "unexpected link")
    check(run("llvm-nm", "-u", "machine.o", cwd=out).split() == ["U", "firstlight_start"],
          "unexpected machine imports")
    (out / "symbols.txt").write_text(run("llvm-nm", "-n", "-S", ELF, cwd=out) + "\n")
    (out / "disassembly.txt").write_text(run("llvm-objdump", "-d", ELF, cwd=out) + "\n")
    sources = [*sorted(SOURCE.glob("*.blood")), SOURCE / "ram.ld", *sorted(MACHINE.glob("*.blood")),
               *SUPPORT, Path(b.base["__file__"]), Path(b.__file__), Path(__file__).resolve()]
    outputs = [*inputs, "machine.ll", "machine.o", "symbols.txt", "relay.map", "disassembly.txt", ELF]
    proof = {
        "scope": "Blood SRAM relay only; simulation", "link_trace": [trace],
        "blood": reference["blood"], "blood-esp": b.base["REV"], "roots": roots,
        "tools": {tool: reference["tools"][tool] for tool in tools},
        "retarget_sha256": b.base["RETARGET_SHA"],
        "inputs": {str(p.relative_to(ROOT)): digest(p) for p in sources},
        "sha256": {p: digest(out / p) for p in outputs},
    }
    (out / "provenance.json").write_text(json.dumps(proof, indent=2) + "\n")
    print(ELF, proof["sha256"][ELF], "linked:", trace)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("tag")
    args = parser.parse_args()
    if not re.fullmatch("[a-z0-9]+", args.tag):
        parser.error("expected a fresh lowercase alphanumeric tag")
    build(args.blood_esp.resolve(), ROOT / ".local" / ("relay-" + args.tag))
