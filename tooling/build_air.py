"""Build a standalone ILP32 Blood frame port. No vendor archive, C object or flash image."""
import argparse
import importlib.util
import json
from hashlib import sha256
from pathlib import Path
import re
import runpy
from shutil import copyfile
from subprocess import check_output

import air_ledger

net = runpy.run_path(str(Path(__file__).with_name("build-network.py")))
ROOT, REV, FEATURES = net["ROOT"], net["REV"], net["FEATURES"]
run, check, digest = net["run"], net["check"], net["digest"]
base, supervised, standalone = net["base"], net["supervised"], net["standalone"]
AIR, CHECK = ROOT / "runtime/air", ROOT / "runtime/aircheck"
SUPPORT = [supervised["SOURCE"] / "control.ll", net["ETHER"] / "support.ll"]
# Blood name, external symbol, ILP32 return, argument types (p = byte pointer).
ABI = [
    ("begin", "lab_begin", "i32", "i"),
    ("tick", "lab_tick", "i32", "ii"),
    ("receive", "lab_ingress", "i32", "pii"),
    ("complete", "lab_complete", "i32", "i"),
    ("event", "wifi_rt_on_event", "void", "ipi"),
    ("poll", "wifi_rt_poll_rx", "i32", "pi"),
    ("send", "wifi_rt_send_tx", "i32", "pi"),
    ("mac", "wifi_rt_get_mac", "void", "p"),
    ("status", "wifi_rt_status", "i32", ""),
    ("now", "wifi_rt_now_ms", "i64", ""),
    ("received", "wifi_rt_rx_count", "i32", ""),
    ("sent", "wifi_rt_tx_count", "i32", ""),
    ("dropped", "wifi_rt_rx_drops", "i32", ""),
]
EXPORTS = net["EXPORTS"] + "," + ",".join(row[1] for row in ABI)
PINS = {
    "compiler/wifi_rt/wifi_rt.h": "0d3f4979e1a6585877c1c5e22125024c42a76c320f02fc658966e3500a1f9114",
    "compiler/wifi_rt/wifi_phy_c6.c": "e32b1edb97603d3e190cfc99e66ca114b4e9d0b0d13a90b1016a5e775270cf79",
}


def expose(ir, roots):
    """Only ABI edits. ILP32 pointer casts and Blood unit to void have no RV32 instructions."""
    ir, n = re.subn(r"(?ms)^define hidden fastcc noundef i8 @blood\$air_air\.main\$[0-9a-f]{32}\(\).*?^\}", "", ir)
    check(n == 1, "frontend reachability root")
    for name, symbol, result, types in ABI:
        lowered = "i8" if result == "void" else "noundef " + result
        pattern = (rf"(?m)^define internal fastcc {lowered} (@blood\$air_air\.{name}\$[0-9a-f]{{32}})"
                   r"\(([^)]*)\) noinline [^{}\n]*\{\nentry_alloca:\n")
        match, = re.finditer(pattern, ir)
        check(match[2] == ", ".join(f"i32 noundef %arg_{i}" for i in range(len(types))),
              "unexpected Blood ABI: " + name)
        roots[symbol] = match[1]
        args, casts = [], []
        for i, kind in enumerate(types):
            if kind == "p":
                args.append(f"ptr %p{i}")
                casts.append(f"  %arg_{i} = ptrtoint ptr %p{i} to i32\n")
            else:
                args.append(f"i32 %arg_{i}")
        head = (f'define dso_local {result} @{symbol}({", ".join(args)}) noinline minsize '
                'nounwind section ".flash.text" align 2 {\nentry_alloca:\n')
        stop = ir.index("\n}", match.end())
        body = ir[match.end():stop]
        if result == "void":
            body, count = re.subn(r"(?m)^  (%r_\d+) = select i1 true, i8 0, i8 0\n  ret i8 \1$",
                                  "  ret void", body)
            body, early = re.subn(r"(?m)^  ret i8 0$", "  ret void", body)
            check(count == 1 and early == int(name == "event") and "ret i8" not in body,
                  "unexpected unit return")
        ir = ir[:match.start()] + head + "".join(casts) + body + ir[stop:]
        check(match[1] not in ir, "reference to old calling convention")
    return ir


def toolchain(upstream):
    rt = base["load_retarget"](upstream)
    ref = json.loads((ROOT / "docs/firstlight/provenance.json").read_text())
    check(run("blood", "--version") == ref["blood"], "wrong Blood")
    for tool in net["TOOLS"]:
        check(ref["tools"][tool] in run(tool, "--version").splitlines(), "unexpected " + tool)
    for path, sha in PINS.items():
        data = check_output(["git", "--no-replace-objects", "show", REV + ":" + path], cwd=upstream)
        check(sha256(data).hexdigest() == sha, "unexpected upstream boundary")
    return rt, ref


def prepare_check(rt, out):
    # Reuse the same pre-stack zeroing and trap as the network experiment.
    src = out / "source"
    src.mkdir()
    start = net["ETHER"] / "start"
    copyfile(start / "package.blood", src / "package.blood")
    (src / "reset.blood").write_text(net["adapt"](start / "reset.blood",
        ("while cursor < 0x4083_0000", "while cursor < 0x4083_6000")))
    roots = {"_start": supervised["lower"](rt, out, "supervised.reset.main", "_start", ".text.start"),
             "trap": standalone["compile_root"](rt, out, *standalone["ROOTS"][2])}
    spec = importlib.util.spec_from_file_location("aircheck", ROOT / "tooling/build-standalone.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    b.MACHINE = CHECK
    roots["esp_app_main"] = b.compile_root(rt, out, "aircheck.main", "esp_app_main", ".flash.text", 2)
    loops, = net["lower"](rt, net["MOVES"], "moves.main", out / "moves-ir")
    (out / "moves.ll").write_text(net["memory"](loops, roots))
    (out / "target.ll").write_text(net["adapt"](standalone["TARGET"], ("16384", "131072")))
    (out / "ram.ld").write_text(net["adapt"](base["ABI"] / "ram.ld",
        ("LENGTH = 64K", "LENGTH = 192K"), ("ram) + 48K,", "ram) + 64K,"),
        ("ram) + 48K (NOLOAD)", "ram) + 64K (NOLOAD)"),
        (".rodata : ALIGN(4)", ".rodata ORIGIN(ram) + 48K :"), ("== 16K", "== 128K")))
    return roots, {}, ["_start.ll", "esp_app_main.ll", "trap.ll", "moves.ll", "target.ll"]


def prepare_port(rt, out, roots):
    ir, = net["lower"](rt, AIR, "air.main", out / "air-ir")
    (out / "air.ll").write_text(expose(ir, roots))
    path = out / "ram.ld"
    path.write_text(net["adapt"](path,
        ("LENGTH = 192K", "LENGTH = 216K"),
        ('    ASSERT(SIZEOF(.stack) == 128K, "incorrect stack size")',
         '    ASSERT(SIZEOF(.stack) == 128K, "incorrect stack size")\n'
         '    .port ORIGIN(ram) + 192K (NOLOAD) : { . += 24K; } > ram')))


def compile_all(out, inputs):
    run("llvm-link", *inputs, *SUPPORT, "-o", "linked.bc", cwd=out)
    linked = run("opt", "-passes=verify", "-S", "linked.bc", "-o", "-", cwd=out)
    net["abi"](linked)
    for _, name, result, types in ABI:
        pattern = r"^define .*?\b"+result+" @"+name+r"\(([^)]*)\)"
        args, = re.findall(pattern, linked, re.M)
        check([x.split()[0] for x in args.split(",") if x] ==
              ["ptr" if t == "p" else "i32" for t in types], "wrong ABI " + name)
    run("opt", "-internalize-public-api-list=" + EXPORTS,
        "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
        "linked.bc", "-S", "-o", "machine.ll", cwd=out)
    run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=" + FEATURES, "-target-abi=ilp32",
        "-O2", "--riscv-min-jump-table-entries=65536", "-filetype=obj", "machine.ll", "-o", "machine.o", cwd=out)
    trace = run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined", "--fatal-warnings",
                "--trace", "-T", "ram.ld", "-Map=air.map", "-o", "air.elf", "machine.o", cwd=out)
    check(trace == "machine.o", "unapproved link")
    for f in ("machine.o", "air.elf"):
        check(not run("llvm-nm", "-u", f, cwd=out), "unresolved symbol")
    (out / "symbols.txt").write_text(run("llvm-nm", "-n", "-S", "air.elf", cwd=out) + "\n")
    (out / "disassembly.txt").write_text(run("llvm-objdump", "-d", "air.elf", cwd=out) + "\n")


def dependencies():
    files = [*sorted(AIR.glob("*.blood")), *sorted(CHECK.glob("*.blood")), Path(__file__).resolve(),
             Path(air_ledger.__file__).resolve()]
    return {**net["snapshot"](False), **{p: digest(p) for p in files}}


def emit(out, ref, roots, pins, inputs, captured, scope):
    compile_all(out, inputs)
    air_ledger.relink(out)
    ledger = air_ledger.inspect(out)
    check(all(digest(p) == sha for p, sha in captured.items()), "source changed during build")
    outputs = [*inputs, "ram.ld", "linked.bc", "machine.ll", "machine.o", "symbols.txt", "air.map", "disassembly.txt", "air.elf"]
    outputs.extend(p.name for p in sorted(out.glob("part-*.ll")))
    proof = {
        "scope": scope + "; no flash image, sockets or radio",
        "blood": ref["blood"], "blood-esp": REV, "retarget_sha256": base["RETARGET_SHA"],
        "tools": {tool: ref["tools"][tool] for tool in net["TOOLS"]}, "roots": roots,
        "upstream": {**PINS, **pins}, "link_trace": ["machine.o"],
        "inputs": {str(p.relative_to(ROOT)): sha for p, sha in captured.items()},
        "sha256": {p: digest(out / p) for p in outputs}, "ledger": ledger,
    }
    (out / "provenance.json").write_text(json.dumps(proof, indent=2) + "\n")
    print(proof["sha256"]["air.elf"], ledger["rx"], ledger["bytes"])


def build(upstream, tag):
    check(re.fullmatch("[a-z0-9]+", tag), "expected fresh lowercase alphanumeric tag")
    captured = dependencies()
    rt, ref = toolchain(upstream)
    out = ROOT / ".local" / ("air-" + tag)
    out.mkdir(parents=True, exist_ok=False)
    roots, pins, inputs = prepare_check(rt, out)
    prepare_port(rt, out, roots)
    emit(out, ref, roots, pins, inputs + ["air.ll"], captured, "RV32 cooperative frame ABI probe")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("blood_esp", type=Path)
    p.add_argument("tag")
    a = p.parse_args()
    build(a.blood_esp.resolve(), a.tag)
