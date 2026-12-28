"""Link a separate, offline RV32 NetStack through the cooperative Blood frame ABI."""
import argparse
from pathlib import Path
import re
from shutil import copyfile
from subprocess import check_output

import build_air as port
from build_air import ROOT, REV, base, check, digest, net, run, standalone, supervised

APP = ROOT / "runtime/airnet"
CLIENT = ROOT / "runtime/station/client.blood"


def stage(upstream, out):
    ws = out / "ws"
    local, lib = ws / "ether", ws / "blood_net"
    local.mkdir(parents=True)
    lib.mkdir()
    copyfile(net["ETHER"] / "workspace.blood", ws / "workspace.blood")
    pins = {}
    for stem in net["NET"]:
        name = f"net/blood_net/{stem}.blood"
        dest = lib / f"{stem}.blood"
        dest.write_bytes(check_output(["git", "--no-replace-objects", "show", REV+":"+name], cwd=upstream))
        pins[name] = digest(dest)
    # Use the same three station helpers verbatim. No replacement of the
    # upstream packet, timer or DHCP implementations.
    client = CLIENT.read_text()
    helpers = client[client.index("@overflow(wrap)\npriv fn expired("):client.index("// The stack stays")]
    check(re.findall(r"(?m)^priv fn (\w+)", helpers) == ["expired", "address", "respond"], "station helpers")
    copyfile(APP / "package.blood", local / "package.blood")
    (local / "main.blood").write_text(net["adapt"](APP / "main.blood", ("// @station-helpers", helpers)))
    return pins


def application(rt, out):
    modules = net["lower"](rt, out / "ws/ether", "ether.main", out / "app-ir")
    entry = r"(?m)^define hidden fastcc noundef i8 (@blood\$ether_ether\.main\$[0-9a-f]{32})\(\) [^{}\n]*\{"
    index, match = net["single_entry"](modules, entry)
    header = 'define dso_local zeroext i8 @esp_app_main() minsize noinline nounwind section ".flash.text" align 2 {'
    modules[index] = modules[index][:match.start()] + header + modules[index][match.end():]
    (out / "globals.ll").write_text(net["constants"](modules, out / "app-ir"))
    files = []
    for i, ir in enumerate(modules):
        functions = re.findall(r"(?m)^define .*?@([^ (]+)\(", ir)
        check(functions and all(fn == "esp_app_main" or fn.startswith((
            "blood$ether_ether.", "blood$blood_net_blood_net.", "blood$std.Eq_for_slice_T_",
            "blood$std.Eq_for_u8_", "blood$std.slice.eq_", "blood$std.slice_eq_nonempty_"))
            for fn in functions), "unapproved user definition")
        files.append(f"part-{i}.ll")
        (out / files[-1]).write_text(ir)
    run("llvm-link", *files, "-S", "-o", "ether.ll", cwd=out)
    return match[1]


def prepare(rt, out):
    # Reset and stack/port reservations are identical to the small ABI probe.
    src = out / "source"
    src.mkdir()
    start = net["ETHER"] / "start"
    copyfile(start / "package.blood", src / "package.blood")
    (src / "reset.blood").write_text(net["adapt"](start / "reset.blood",
        ("while cursor < 0x4083_0000", "while cursor < 0x4083_6000")))
    roots = {"_start": supervised["lower"](rt, out, "supervised.reset.main", "_start", ".text.start"),
             "trap": standalone["compile_root"](rt, out, *standalone["ROOTS"][2]),
             "esp_app_main": application(rt, out)}
    loops, = net["lower"](rt, net["MOVES"], "moves.main", out / "moves-ir")
    (out / "moves.ll").write_text(net["memory"](loops, roots))
    (out / "target.ll").write_text(net["adapt"](standalone["TARGET"], ("16384", "131072")))
    (out / "ram.ld").write_text(net["adapt"](base["ABI"] / "ram.ld",
        ("LENGTH = 64K", "LENGTH = 192K"), ("ram) + 48K,", "ram) + 64K,"),
        ("ram) + 48K (NOLOAD)", "ram) + 64K (NOLOAD)"),
        (".rodata : ALIGN(4)", ".rodata ORIGIN(ram) + 48K :"), ("== 16K", "== 128K")))
    port.prepare_port(rt, out, roots)
    return roots


def build(upstream, tag):
    check(re.fullmatch("[a-z0-9]+", tag), "expected fresh lowercase alphanumeric tag")
    files = [*sorted(APP.glob("*.blood")), CLIENT, Path(__file__).resolve()]
    captured = {**port.dependencies(), **{p: digest(p) for p in files}}
    rt, ref = port.toolchain(upstream)
    out = ROOT / ".local" / ("airnet-" + tag)
    out.mkdir(parents=True, exist_ok=False)
    pins = stage(upstream, out)
    roots = prepare(rt, out)
    inputs = ["_start.ll", "ether.ll", "trap.ll", "moves.ll", "globals.ll", "target.ll", "air.ll"]
    port.emit(out, ref, roots, pins, inputs, captured, "RV32 cooperative frame ABI and NetStack")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("blood_esp", type=Path)
    p.add_argument("tag")
    a = p.parse_args()
    build(a.blood_esp.resolve(), a.tag)
