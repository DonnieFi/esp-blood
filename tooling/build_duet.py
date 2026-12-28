"""One RV32 core, two Blood stacks, no external packet source. Never opens a port."""
import argparse
import json
from pathlib import Path
import re
from shutil import copyfile
from subprocess import check_output

import build_air as port
import build_airnet as lab
import build_lease as lease
import duet_ledger
from build_air import ROOT, REV, FEATURES, base, check, digest, net, run, standalone, supervised

SOURCE = ROOT / "runtime/duet"
REFERENCE = ROOT / "docs/firstlight/lease.json"
IR = ["_start.ll", "ether.ll", "trap.ll", "moves.ll", "globals.ll", "target.ll"]


def dependencies():
    files = net["snapshot"](False)
    for stem in ("main", "package"):
        del files[net["ETHER"] / (stem + ".blood")]
    deps = [Path(p).resolve() for p in (__file__, port.__file__, lab.__file__, lease.__file__,
                                       port.air_ledger.__file__, duet_ledger.__file__)]
    deps += [SOURCE / "main.blood", SOURCE / "package.blood", REFERENCE,
             lease.POLICY / "LICENSE.blood-esp", *(lease.POLICY / (s+".patch") for s in lease.AFTER)]
    return {**files, **{p: digest(p) for p in deps}}


def prepare(upstream, rt, out):
    ws, start = out / "ws", out / "source"
    lib, app = ws / "blood_net", ws / "ether"
    lib.mkdir(parents=True)
    app.mkdir()
    start.mkdir()
    pins = {}
    for stem in net["NET"]:
        name = f"net/blood_net/{stem}.blood"
        dest = lib / (stem + ".blood")
        dest.write_bytes(check_output(["git", "--no-replace-objects", "show", REV+":"+name], cwd=upstream))
        pins[name] = digest(dest)
    notice = check_output(["git", "--no-replace-objects", "show", REV+":LICENSE"], cwd=upstream)
    check(notice == (lease.POLICY / "LICENSE.blood-esp").read_bytes(), "upstream notice")
    lease.overlay(lib, pins, json.loads(REFERENCE.read_text()))
    copyfile(net["ETHER"] / "workspace.blood", ws / "workspace.blood")
    for file in ("package.blood", "main.blood"):
        copyfile(SOURCE / file, app / file)
    src = net["ETHER"] / "start"
    copyfile(src / "package.blood", start / "package.blood")
    adapt = net["adapt"]
    # Scrub the stack and both slots before establishing SP below the slots.
    (start / "reset.blood").write_text(adapt(src / "reset.blood",
        ("while cursor < 0x4083_0000", "while cursor < 0x4085_2000"),
        ("Reset.stack(0x4083_0000)", "Reset.stack(0x4085_0000)")))
    roots = {"_start": supervised["lower"](rt, out, "supervised.reset.main", "_start", ".text.start"),
             "trap": standalone["compile_root"](rt, out, *standalone["ROOTS"][2]),
             "esp_app_main": lab.application(rt, out)}
    loops, = net["lower"](rt, net["MOVES"], "moves.main", out / "moves-ir")
    (out / "moves.ll").write_text(net["memory"](loops, roots))
    (out / "target.ll").write_text(adapt(standalone["TARGET"], ("16384", "262144")))
    (out / "ram.ld").write_text(adapt(base["ABI"] / "ram.ld",
        ("LENGTH = 64K", "LENGTH = 328K"), ("ram) + 48K,", "ram) + 64K,"),
        ("ram) + 48K (NOLOAD)", "ram) + 64K (NOLOAD)"),
        (".rodata : ALIGN(4)", ".rodata ORIGIN(ram) + 48K :"), ("== 16K", "== 256K"),
        ('"incorrect stack size")', '"incorrect stack size")\n    .wire ORIGIN(ram) + 320K (NOLOAD) : { . += 8K; } > ram')))
    return roots, pins


def compile_all(out):
    run("llvm-link", *IR, *port.SUPPORT, "-o", "linked.bc", cwd=out)
    net["abi"](run("opt", "-passes=verify", "-S", "linked.bc", "-o", "-", cwd=out))
    run("opt", "-internalize-public-api-list=" + net["EXPORTS"],
        "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
        "linked.bc", "-S", "-o", "machine.ll", cwd=out)
    run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=" + FEATURES, "-target-abi=ilp32",
        "-O2", "--riscv-min-jump-table-entries=65536", "-filetype=obj", "machine.ll", "-o", "machine.o", cwd=out)
    trace = run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined", "--fatal-warnings",
                "--trace", "-T", "ram.ld", "-Map=duet.map", "-o", "duet.elf", "machine.o", cwd=out)
    check(trace == "machine.o", "unexpected link input")
    for f in ("machine.o", "duet.elf"):
        check(not run("llvm-nm", "-u", f, cwd=out), "unresolved symbol")
    (out / "symbols.txt").write_text(run("llvm-nm", "-n", "-S", "duet.elf", cwd=out) + "\n")
    (out / "disassembly.txt").write_text(run("llvm-objdump", "-d", "duet.elf", cwd=out) + "\n")


def build(upstream, tag):
    check(re.fullmatch("[a-z0-9]+", tag), "fresh lowercase alphanumeric tag required")
    captured = dependencies()
    rt = base["load_retarget"](upstream)
    ref = json.loads((ROOT / "docs/firstlight/provenance.json").read_text())
    check(run("blood", "--version") == ref["blood"], "wrong Blood")
    for tool in net["TOOLS"]:
        check(ref["tools"][tool] in run(tool, "--version").splitlines(), "wrong " + tool)
    out = ROOT / ".local" / ("duet-" + tag)
    out.mkdir(parents=True, exist_ok=False)
    roots, pins = prepare(upstream, rt, out)
    compile_all(out)
    ledger = duet_ledger.inspect(out)
    check(all(digest(p) == h for p, h in captured.items()), "source changed during build")
    outputs = [*IR, "source/reset.blood", "ram.ld", "linked.bc", "machine.ll", "machine.o",
               "symbols.txt", "duet.map", "disassembly.txt", "duet.elf"]
    outputs.extend(p.name for p in sorted(out.glob("part-*.ll")))
    proof = {
        "scope": "Two Blood stacks on one RV32 CPU; no host producer, socket, radio or flash image",
        "blood": ref["blood"], "blood-esp": REV, "retarget_sha256": base["RETARGET_SHA"],
        "tools": {tool: ref["tools"][tool] for tool in net["TOOLS"]}, "roots": roots,
        "upstream": pins, "lease_overlay": lease.AFTER, "link_trace": ["machine.o"],
        "inputs": {str(p.relative_to(ROOT)): sha for p, sha in captured.items()},
        "sha256": {p: digest(out / p) for p in outputs}, "ledger": ledger,
    }
    (out / "provenance.json").write_text(json.dumps(proof, indent=2) + "\n")
    print(proof["sha256"]["duet.elf"], ledger["rx"], ledger["bytes"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("blood_esp", type=Path)
    p.add_argument("tag")
    a = p.parse_args()
    build(a.blood_esp.resolve(), a.tag)
