"""Build the freestanding C6 and storage programs from Blood roots. Offline; no flash image."""
import argparse
import importlib.util
import json
import re
from pathlib import Path
from shutil import copyfile, copytree
from subprocess import check_output

import build_c6 as old
import c6_services as services
from build_air import FEATURES, REV, ROOT, base, check, digest, net, run, supervised
from c6_ledger import INPUTS as PAIR
from c6_ledger import LABELS
from elf_ledger import digest as sha256
from elftools.elf.elffile import ELFFile

BOOT = ROOT / "firmware/c6boot"
TARGET = ROOT / "tooling/c6target"
# .text hashes from the original supervised ELFs bound by the old ledgers.
SUPERVISED = {
    "cpu": "e7d1e2e0eb2f2b43765a1dde61517c0e9cfb765a6bc7e26ec5845cd5b2864177",
    "clock": "6cb8ed5dcd2e4ef04ce52b1e27af26770015709da64bec4ed913df52f34f2f71",
    "watch": "7e0377d4bd276d8f591ac08890fb0285061f1cbbcc01ad986e3a81f1a4f88e74",
    "pins": "9a5d029eadfc20e8cf1a3f5ee48e304bfe7cd621fda1202a41b77b5a6a19bfd5",
    "tx": "5c2fee247d1cd42fe3fda6c69bd1ef9998912cca77231fd260e11cb72c506fab",
    "pace": "6c489af31208633bd5b01e39a58d55855a9194234c41bb7984c632ce7e7022a9",
    "session": "8c614beb7e6de35601b390163539a4856add1a5c3c3c497f3da1a22018f3234e",
    "arrival": "65a98a9e315a38003928875f124da450fb020f3ff646c3368d84c5278eb15a4c",
    "owned": "aade4e22c2f876c9cc12fa6e00a8941c0028dac68b2482038f533a2c3e068d5b",
    "inherited": "3e998006baed1ad2b5b4d40648253ab8cf890a1d13d255f1b6ba85631442e6e7",
    "beacon": "b7c241dd637c855524887a1da88e5d2cdafeabef72e1277e078ac0a19b73a907",
    "signal": "479c2b09fb658a2bb4fdb4495090584591043b68effc681575c1c114abf6d035",
    "witness": "f1cde5b4b7d6d84216daaf15751b397819163268095103f96444ce4ddd84b33c",
}
NETWORK = ("duet", "wake")
STEMS = {"flight": "relay", "duet": "duet", "wake": "air", "store": "store",
         **dict.fromkeys(SUPERVISED, "supervised")}
INPUTS = {
    **PAIR, **dict.fromkeys(SUPERVISED, PAIR["flight"]),
    "wake": [*PAIR["duet"][:-1], "air.ll", "failures.ll"],
    "store": ["reset.ll", "esp_app_main.ll", "moves.ll", "sram.ll", "failures.ll"],
}
STORE_EXPORTS = ",".join(["_start", "esp_app_main", "stack", "memcpy", *services.HOOKS])


def select(exe, mode, src, dest):
    data = check_output([exe, mode], input=src.read_bytes())
    check(data and b"INLINEASM" not in data and b" asm " not in data, "unexpected assembly")
    dest.write_bytes(data)


def prepare(rt, upstream, folder, profile, pins, boot=BOOT):
    out = folder / profile
    # Use a private compiler instance so this does not reconfigure the other builders.
    spec = importlib.util.spec_from_file_location("roots", ROOT / "tooling/build-standalone.py")
    front = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(front)
    target = folder / "c6target"
    if profile == "store":
        out.mkdir()
        front.MACHINE = boot / "store"
        front.compile_root(rt, out, "storereset.main", "_start", ".text.start", 2)
        select(target, "reset", out / "_start.ll", out / "reset.ll")
        copyfile(folder / "sram.ll", out / "sram.ll")
        services.store_app(rt, out, front, boot)
        services.failures(rt, out, boot, profile)
        return

    copytree(boot / "entry", out / "entry")
    layout = out / "entry/layout.blood"
    if profile in SUPERVISED:
        layout.write_text(net["adapt"](boot / "layout/supervised.blood",
                          ("= VECTOR_SESSION", "= VECTOR_"+profile.upper())))
    else:
        copyfile(boot / "layout" / (profile+".blood"), layout)
    front.MACHINE = out / "entry"
    front.compile_root(rt, out, "nativeentry.main", "_start", ".text.start", 2)
    front.MACHINE = boot / "trap"
    front.compile_root(rt, out, "machine.fault.main", "trap", ".iram1.text", 256)
    (out / "trap.ll").rename(out / "capture.ll")
    select(target, "reset", out / "_start.ll", out / "reset.ll")
    select(target, "ops", out / "capture.ll", out / "trap.ll")
    copyfile(folder / "sram.ll", out / "sram.ll")

    if profile in NETWORK:
        services.failures(rt, out, boot, profile)
    if profile == "wake":
        services.wake_app(rt, upstream, out, pins[profile])
        return
    if profile == "duet":
        # Only the pinned application, data and copy/fill loops. Never link
        # the control builder's old reset or trap roots.
        control = out / "control"
        control.mkdir()
        pin = pins[profile]
        old.lower_duet(rt, upstream, control, pin)
        for key in ("ether.ll", "moves.ll", "globals.ll", "ram.ld"):
            check(digest(control / key) == pin["sha256"][key], "Duet drift: "+key)
            copyfile(control / key, out / key)
        return

    app = out / "app"
    app.mkdir()
    if profile == "flight":
        # Same Flight policy. Bind its existing instruction sync service to
        # the same target intrinsic as reset instead of a support function.
        for name in ("package.blood", "main.blood"):
            (app / name).write_text(net["adapt"](old.FLIGHT / name,
                                   ('"rv_sync"', '"__blood_c6_fence_instruction"')))
        entry = "relay.main"
        copyfile(old.FLIGHT / "ram.ld", out / "ram.ld")
    else:
        check(profile in SUPERVISED, "unknown profile")
        for name in ("clock", "driver", "pins", "session", "watch"):
            copyfile(supervised["SOURCE"] / (name+".blood"), app / (name+".blood"))
        copyfile(supervised["SOURCE"] / "probes" / (profile+".blood"), app / "entry.blood")
        for name in ("cpu.blood", "package.blood"):
            copyfile(boot / "session" / name, app / name)
        (app / "layout.blood").write_text(net["adapt"](layout, ("namespace nativeentry", "namespace supervised")))
        entry = "supervised.main"
        copyfile(base["ABI"] / "ram.ld", out / "ram.ld")
    front.MACHINE = app
    front.compile_root(rt, out, entry, "esp_app_main", ".flash.text", 2)
    (out / "esp_app_main.ll").rename(out / "policy.ll")
    select(target, "ops", out / "policy.ll", out / "esp_app_main.ll")


def compile_one(folder, profile, listing):
    out, stem = folder / profile, STEMS[profile]
    inputs = INPUTS[profile]
    check(all(" asm " not in (out / n).read_text() for n in inputs), "inline assembly")
    run("llvm-link", *inputs, "-o", "linked.bc", cwd=out)
    exports = "_start,esp_app_main,trap,stack,esp_mmio_read32,esp_mmio_write32"
    flags = ["-mtriple=riscv32-unknown-none-elf", "-mattr="+FEATURES, "-target-abi=ilp32", "-O2"]
    if profile == "store":
        exports = STORE_EXPORTS
    if profile in NETWORK:
        abi = services.network_abi if profile == "wake" else net["abi"]
        abi(run("opt", "-passes=verify", "-S", "linked.bc", "-o", "-", cwd=out))
        exports = services.port.EXPORTS if profile == "wake" else net["EXPORTS"]
        flags.append("--riscv-min-jump-table-entries=65536")
    run("opt", "-internalize-public-api-list="+exports,
        "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
        "linked.bc", "-S", "-o", "machine.ll", cwd=out)
    run("llc", *flags, "-stop-after=finalize-isel", "machine.ll", "-o", "raw.mir", cwd=out)
    select(folder / "c6target", "early", out / "raw.mir", out / "selected.mir")
    run("llc", *flags, "-start-after=finalize-isel", "-stop-after=branch-relaxation",
        "selected.mir", "-o", "relaxed.mir", cwd=out)
    select(folder / "c6target", "late", out / "relaxed.mir", out / "direct.mir")
    run("llc", *flags, "-start-after=branch-relaxation", "direct.mir", "-filetype=obj",
        "-o", "selected.o", cwd=out)
    labels = ["park"] if profile == "store" else LABELS
    run("llvm-objcopy", *("--globalize-symbol="+s for s in labels), "selected.o", "machine.o", cwd=out)
    elf = stem+".elf"
    trace = run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined", "--fatal-warnings",
                "--trace", "-T", "ram.ld", "-Map="+stem+".map", "machine.o", "-o", elf, cwd=out)
    check(trace == "machine.o" and not run("llvm-nm", "-u", elf, cwd=out), "unreviewed link")
    check(run("llvm-nm", "-u", "machine.o", cwd=out).split() ==
          (["U", "firstlight_start"] if profile == "flight" else []), "unexpected imports")
    for path, args in (("symbols.txt", ["llvm-nm", "-n", "-S"]), ("disassembly.txt", ["llvm-objdump", "-d"])):
        (out / path).write_text(run(*args, elf, cwd=out)+"\n")
    if profile in SUPERVISED:
        with (out / elf).open("rb") as f:
            code = ELFFile(f).get_section_by_name(".text").data()
        check(sha256(code) == SUPERVISED[profile], profile + ": changed executable")
    elif profile == "store":
        check("define dso_local ptr @memcpy(ptr %dst, ptr %src, i32 %arg_2)" in
              (out / "moves.ll").read_text(), "copy ABI")
    else:
        for name in ("disassembly.txt", "symbols.txt"):
            check(digest(out / name) == listing[name], profile + ": changed " + name)
    print(profile, digest(out / elf), "linked from Blood", flush=True)
    return inputs


def build(upstream, tag):
    check(re.fullmatch("[a-z0-9]+", tag), "fresh lowercase alphanumeric tag required")
    folder = ROOT / ".local" / ("roots-"+tag)
    check(not folder.exists() and not folder.is_symlink(), "choose a fresh output tag")
    rt = base["load_retarget"](upstream)
    pins = {k: json.loads(path.read_bytes()) for k, path in {**old.PINS, **services.PINS}.items()}
    for program, pin in pins.items():
        if program != "store":
            check(run("blood", "--version") == pin["blood"] and pin["blood-esp"] == REV, "toolchain")
            check(all(v in run(k, "--version").splitlines() for k, v in pin["tools"].items()), "LLVM pin")
        for name, sha in pin["inputs"].items():
            if not name.endswith((".ll", ".s")):
                check(digest(ROOT / name) == sha, "changed source: "+name)
    folder.mkdir(parents=True)
    # Reuse just the verified pointer/volatility pass. No old CPU or trap definitions.
    run("blood", "build", "c6isel.main", "--release", "-o", folder / "access", cwd=old.DRIVER)
    run("blood", "build", "c6target.main", "--release", "-o", folder / "c6target", cwd=TARGET)
    bus, = net["lower"](rt, old.BUS, "sram.main", folder / "sram-ir")
    (folder / "source.ll").write_text(bus)
    select(folder / "access", "bus", folder / "source.ll", folder / "sram.ll")
    bindings = {}
    for profile in STEMS:
        prepare(rt, upstream, folder, profile, pins)
        listing = None if profile in SUPERVISED else pins[profile]["sha256"]
        bindings[profile] = compile_one(folder, profile, listing)
    (folder / "link-inputs.json").write_text(json.dumps(bindings, indent=2)+"\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("blood_esp", type=Path)
    p.add_argument("tag")
    a = p.parse_args()
    build(a.blood_esp.resolve(), a.tag)
