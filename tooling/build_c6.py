"""Source-only C6 POC. Flight and confirmed Duet, without the legacy support IR."""
import argparse
import importlib.util
import json
import re
from pathlib import Path
from shutil import copyfile
from subprocess import check_output

import build_airnet as app
import build_lease as lease
from build_air import FEATURES, REV, ROOT, base, check, digest, net, run, supervised
from build_duet_confirmed import CONFIRMED
from build_duet_sized import AFTER
from build_flight import SOURCE as FLIGHT

DRIVER = ROOT / "tooling/c6isel"
BUS = ROOT / "firmware/sram_bus"
DOC = ROOT / "docs/firstlight"
PINS = {"duet": DOC / "duet-confirmed.json", "flight": DOC / "flight.json"}
DUET = ROOT / "runtime/duet"


def lower_flight(rt, out):
    # Private instance: never change the machine package for the other builds.
    spec = importlib.util.spec_from_file_location("c6", ROOT / "tooling/build-standalone.py")
    compiler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(compiler)
    compiler.compile_root(rt, out, *compiler.ROOTS[2])
    compiler.MACHINE = FLIGHT
    compiler.compile_root(rt, out, "relay.reset.main", "_start", ".text.start", 2)
    compiler.compile_root(rt, out, "relay.main", "esp_app_main", ".flash.text", 2)
    copyfile(FLIGHT / "ram.ld", out / "ram.ld")
    return ["esp_app_main.ll", "trap.ll"]


def lower_duet(rt, upstream, out, pin):
    # Reconstruct the confirmed policy from Blood inputs, without the earlier
    # profile builders (which would also prepare the legacy machine helpers).
    ws, start = out / "ws", out / "source"
    lib, client = ws / "blood_net", ws / "ether"
    lib.mkdir(parents=True)
    client.mkdir()
    start.mkdir()
    sources = {}
    for name in net["NET"]:
        path = f"net/blood_net/{name}.blood"
        dest = lib / Path(path).name
        dest.write_bytes(check_output(["git", "--no-replace-objects", "show", REV+":"+path], cwd=upstream))
        sources[path] = digest(dest)
    lease.overlay(lib, sources, pin)
    check(sources == pin["upstream"], "different Blood network sources")
    copyfile(net["ETHER"] / "workspace.blood", ws / "workspace.blood")
    copyfile(DUET / "package.blood", client / "package.blood")
    source = client / "main.blood"
    copyfile(DUET / source.name, source)
    for patch, expected in (("extent", AFTER), ("tally", CONFIRMED)):
        source.write_bytes(check_output(["patch", "--quiet", "--batch", "--forward", "--posix",
                                         "--fuzz=0", "--reject-file=-", "--output=-", source],
                                        input=(DUET / (patch+".blood.patch")).read_bytes()))
        check(digest(source) == expected, patch + " policy")
    original = net["ETHER"] / "start"
    copyfile(original / "package.blood", start / "package.blood")
    (start / "reset.blood").write_text(net["adapt"](original / "reset.blood",
        ("while cursor < 0x4083_0000", "while cursor < 0x4085_2000"),
        ("Reset.stack(0x4083_0000)", "Reset.stack(0x4085_0000)")))
    (out / "ram.ld").write_text(net["adapt"](base["ABI"] / "ram.ld",
        ("LENGTH = 64K", "LENGTH = 328K"), ("ram) + 48K,", "ram) + 64K,"),
        ("ram) + 48K (NOLOAD)", "ram) + 64K (NOLOAD)"),
        (".rodata : ALIGN(4)", ".rodata ORIGIN(ram) + 48K :"), ("== 16K", "== 256K"),
        ('"incorrect stack size")', '"incorrect stack size")\n    .wire ORIGIN(ram) + 320K (NOLOAD) : { . += 8K; } > ram')))
    supervised["lower"](rt, out, "supervised.reset.main", "_start", ".text.start")
    compiler = supervised["standalone"]
    compiler["compile_root"](rt, out, *compiler["ROOTS"][2])
    app.application(rt, out)
    loops, = net["lower"](rt, net["MOVES"], "moves.main", out / "moves-ir")
    (out / "moves.ll").write_text(net["memory"](loops, {}))
    check(digest(out / "ram.ld") == pin["sha256"]["ram.ld"], "Duet link layout")
    return ["ether.ll", "trap.ll", "moves.ll", "globals.ll"]


def compile_pair_member(folder, rt, upstream, profile, pin):
    out = folder / profile
    out.mkdir()
    duet = profile == "duet"
    inputs = lower_duet(rt, upstream, out, pin) if duet else lower_flight(rt, out)
    for name in ["_start.ll", *inputs]:
        check(digest(out / name) == pin["sha256"][name], "frontend drift: " + name)

    def select(mode, src, dest):
        data = check_output([folder / "c6isel", mode], input=(out / src).read_bytes())
        check(data and b"INLINEASM" not in data and b" asm " not in data, "unexpected assembly")
        (out / dest).write_bytes(data)

    select(profile, "_start.ll", "reset.ll")
    copyfile(folder / "sram.ll", out / "sram.ll")
    inputs = ["reset.ll", *inputs, "sram.ll"]
    exports = "_start,esp_app_main,trap,stack,esp_mmio_read32,esp_mmio_write32"
    flags = ["-mtriple=riscv32-unknown-none-elf", "-mattr="+FEATURES, "-target-abi=ilp32", "-O2"]
    if duet:
        select("failures", "sram.ll", "failures.ll")
        inputs.append("failures.ll")
        flags.append("--riscv-min-jump-table-entries=65536")
        exports += ",memcpy,memset"
    check(all(" asm " not in (out / f).read_text() for f in inputs), "inline assembly input")
    run("llvm-link", *inputs, "-o", "linked.bc", cwd=out)
    if duet:
        net["abi"](run("opt", "-passes=verify", "-S", "linked.bc", "-o", "-", cwd=out))
    run("opt", "-internalize-public-api-list="+exports,
        "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
        "linked.bc", "-S", "-o", "machine.ll", cwd=out)
    run("llc", *flags, "-stop-after=finalize-isel", "machine.ll", "-o", "raw.mir", cwd=out)
    select("early", "raw.mir", "selected.mir")
    run("llc", *flags, "-start-after=finalize-isel", "-stop-after=branch-relaxation",
        "selected.mir", "-o", "relaxed.mir", cwd=out)
    select("late", "relaxed.mir", "direct.mir")
    run("llc", *flags, "-start-after=branch-relaxation", "direct.mir",
        "-filetype=obj", "-o", "selected.o", cwd=out)
    # MIR labels are initially local. Restore visibility for the trace tools;
    # the independent ledger checks every section's contents before/after.
    run("llvm-objcopy", "--globalize-symbol=abi_entry", "--globalize-symbol=park",
        "--globalize-symbol=fault_park", "selected.o", "machine.o", cwd=out)
    name = "duet" if duet else "relay"
    elf = name+".elf"
    trace = run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined", "--fatal-warnings",
                "--trace", "-T", "ram.ld", "-Map="+name+".map", "machine.o", "-o", elf, cwd=out)
    check(trace == "machine.o" and not run("llvm-nm", "-u", elf, cwd=out), "unreviewed link")
    check(run("llvm-nm", "-u", "machine.o", cwd=out).split() ==
          ([] if duet else ["U", "firstlight_start"]), "object imports")
    for path, args in (("symbols.txt", ["llvm-nm", "-n", "-S"]), ("disassembly.txt", ["llvm-objdump", "-d"])):
        (out / path).write_text(run(*args, elf, cwd=out)+"\n")
        check(digest(out / path) == pin["sha256"][path], "changed "+path)
    print(profile, digest(out / elf), "identical disassembly and symbols", flush=True)
    return inputs


def build(upstream, tag):
    check(re.fullmatch("[a-z0-9]+", tag), "fresh lowercase alphanumeric tag required")
    folder = ROOT / ".local" / ("c6-"+tag)
    check(not folder.exists() and not folder.is_symlink(), "choose a fresh output tag")
    rt = base["load_retarget"](upstream)
    pins = {k: json.loads(path.read_bytes()) for k, path in PINS.items()}
    for pin in pins.values():
        check(run("blood", "--version") == pin["blood"] and pin["blood-esp"] == REV, "toolchain")
        check(all(v in run(k, "--version").splitlines() for k, v in pin["tools"].items()), "LLVM pin")
        for name, sha in pin["inputs"].items():
            if not name.endswith(".ll"):
                check(digest(ROOT / name) == sha, "changed source: "+name)
    folder.mkdir(parents=True)
    selector = folder / "c6isel"
    run("blood", "build", "c6isel.main", "--release", "-o", selector, cwd=DRIVER)
    bus, = net["lower"](rt, BUS, "sram.main", folder / "sram-ir")
    (folder / "source.ll").write_text(bus)
    (folder / "sram.ll").write_bytes(check_output([selector, "bus"], input=bus.encode()))
    bindings = {k: compile_pair_member(folder, rt, upstream, k, v) for k, v in pins.items()}
    (folder / "link-inputs.json").write_text(json.dumps(bindings, indent=2)+"\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("blood_esp", type=Path)
    p.add_argument("tag")
    a = p.parse_args()
    build(a.blood_esp.resolve(), a.tag)
