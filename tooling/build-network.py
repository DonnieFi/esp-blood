"""Single-input RV32 Blood network experiment. Produces no flashable image."""
import argparse
import json
from pathlib import Path
import re
import runpy
import subprocess
from shutil import copyfile

from network_ledger import inspect

supervised = runpy.run_path(str(Path(__file__).with_name("build-supervised.py")))
standalone, base = supervised["standalone"], supervised["base"]
ROOT, FEATURES, REV = base["ROOT"], base["FEATURES"], base["REV"]
run, check, digest = base["run"], base["check"], base["digest"]
ETHER, MOVES = ROOT / "runtime/ether", ROOT / "runtime/moves"
NET = "checksum dhcp eth_arp icmp package stack tcp types udp".split()
TOOLS = ("llvm-link", "opt", "llc", "llvm-nm", "ld.lld", "llvm-objdump")
EXPORTS = "_start,esp_app_main,trap,stack,esp_mmio_read32,esp_mmio_write32,memcpy,memset"


def adapt(path, *changes):
    text = path.read_text()
    for old, new in changes:
        check(text.count(old) == 1, f"unexpected template: {path.name} / {old}")
        text = text.replace(old, new)
    return text


def lower(rt, directory, entry, front):
    run("blood", "check", cwd=directory)
    run("blood", "build", entry, "--release", "--emit", "ir", "--target",
        "wasm32-unknown-unknown", "-o", front, cwd=directory)
    modules = [retarget(rt, p) for p in sorted(front.glob("*-shard_*.ll"))
               if re.fullmatch(r"[0-9]+-shard_[0-9]+\.ll", p.name)]
    check(modules, "missing numbered Blood shard")
    return modules


def retarget(rt, shard):
    ir, _, _ = rt.retarget_blood_shard(
        shard.read_text(), is_user_shard=True, tiering="flash", iram_patterns=[],
        flash_patterns=[], noinline_patterns=[], hot_funcs=[], cold_funcs=[],
        target_features=FEATURES, force_all_minsize=True)
    check(" asm " not in ir and "thread_local" not in ir, "unexpected user shard")
    return ir


def memory(ir, roots):
    # Only change the RV32 ABI of these two roots. The casts are ILP32 identities;
    # the loop, access order and returned address must all come from Blood.
    for name, abi in (("copy", "memcpy"), ("fill", "memset")):
        pattern = (rf"(?m)^define internal fastcc noundef i32 (@blood\$moves_moves\.{name}\$[0-9a-f]{{32}})"
                   r"\(i32 noundef %arg_0, i32 noundef %arg_1, i32 noundef %arg_2\) [^{}\n]*\{\nentry_alloca:\n")
        start, = re.finditer(pattern, ir)
        roots[abi] = start[1]
        body = ir[start.end():ir.index("\n}", start.end()) + 2]
        end, = re.finditer(r"(?m)^  ret i32 (%\w+)\n\}", body)
        source = "ptr %src" if name == "copy" else "i32 %arg_1"
        entry = (f'define dso_local ptr @{abi}(ptr %dst, {source}, i32 %arg_2) noinline minsize nounwind '
                 'section ".flash.text" align 2 {\nentry_alloca:\n  %arg_0 = ptrtoint ptr %dst to i32\n')
        if name == "copy":
            entry += "  %arg_1 = ptrtoint ptr %src to i32\n"
        result = f"  %out_ptr = inttoptr i32 {end[1]} to ptr\n  ret ptr %out_ptr\n}}"
        ir = ir[:start.start()] + entry + body[:end.start()] + result + ir[start.end()+end.end():]
    # The build-only root made both loops reachable to the frontend.
    ir, n = re.subn(r"(?ms)^define hidden fastcc noundef i8 @blood\$moves_moves\.main\$[0-9a-f]{32}\(\).*?^\}", "", ir)
    check(n == 1 and "blood$moves_moves." not in ir, "unexpected memory shard")
    return ir


def single_entry(modules, entry):
    result, = [(i, m) for i, text in enumerate(modules) for m in re.finditer(entry, text)]
    return result


def constants(modules, front):
    # Import only the four generated IP/MAC constants, not any host runtime.
    expected = {line.replace("available_externally ", "") for ir in modules for line in ir.splitlines()
                if re.match(r"^@qconst_val_[0-9a-f]{32} = available_externally ", line)}
    shapes = [f"hidden constant [{n} x i8] {value}, align 1"
              for n in [4, 6] for value in ["zeroinitializer", 'c"' + r"\FF"*n + '"']]
    check(sorted(s.split(" = ")[1] for s in expected) == sorted(shapes), "wrong constants")
    names = {s.split()[0] for s in expected}
    actual = [s for file in front.glob("*-const_shard_*.ll") for s in file.read_text().splitlines()
              if s.partition(" ")[0] in names]
    check(len(names) == 4 and sorted(actual) == sorted(expected), "constant definition mismatch")
    return "\n".join(modules[0].splitlines()[1:3] + sorted(actual)) + "\n"


def snapshot(station):
    src = supervised["SOURCE"]
    sources = [*sorted(ETHER.glob("*.blood")), *sorted(MOVES.glob("*.blood")), ETHER / "support.ll",
               *sorted((ETHER / "start").glob("*.blood")), src / "control.ll", ROOT / "docs/firstlight/provenance.json",
               *sorted(standalone["MACHINE"].glob("*.blood")), standalone["TARGET"], base["ABI"] / "ram.ld",
               *(Path(m["__file__"]) for m in (supervised, standalone, base)), Path(__file__).resolve(),
               ROOT / "tooling/network_ledger.py", ROOT / "tooling/elf_ledger.py"]
    if station:
        sources.append(ROOT / "runtime/station/client.blood")
    return {p: digest(p) for p in sources}


def abi(ir):
    # Verify before target-specific optimization can rely on the pointer size.
    for expected in (
        'target datalayout = "e-m:e-p:32:32-i64:64-n32-S128"',
        'target triple = "riscv32-unknown-none-elf"',
        "define dso_local ptr @memcpy(ptr %dst, ptr %src, i32 %arg_2)",
        "define dso_local ptr @memset(ptr %dst, i32 %arg_1, i32 %arg_2)",
        "define i8 @rv_read8(i32 %addr)", "define void @rv_write8(i32 %addr, i8 zeroext %value)",
    ):
        check(ir.count(expected) == 1, "bad network IR ABI: " + expected)


def prepare(rt, upstream, out, captured, station):
    stage = out / "ws"
    net, ether, moves = stage / "blood_net", stage / "ether", out / "moves"
    reset = out / "source"
    for directory in net, ether, moves, reset:
        directory.mkdir(parents=True)
    pins = {}
    for stem in NET:
        path = f"net/blood_net/{stem}.blood"
        target = net / f"{stem}.blood"
        # git show with bytes, not a mutable working file or text normalization.
        target.write_bytes(subprocess.check_output(["git", "--no-replace-objects", "show", f"{REV}:{path}"], cwd=upstream))
        pins[path] = digest(target)
    def stage_file(src, target):
        copyfile(src, target)
        check(digest(target) == captured[src], f"staged source mismatch: {src.name}")

    stage_file(ETHER / "workspace.blood", stage / "workspace.blood")
    for src, target, name in [(ETHER, ether, "main"), (MOVES, moves, "moves")]:
        for stem in (name, "package"):
            stage_file(src / f"{stem}.blood", target / f"{stem}.blood")
    for stem in ("package", "reset"):
        stage_file(ETHER / "start" / f"{stem}.blood", reset / f"{stem}.blood")
    roots = {"_start": supervised["lower"](rt, out, "supervised.reset.main", "_start", ".text.start"),
             "trap": standalone["compile_root"](rt, out, *standalone["ROOTS"][2])}
    if station:
        stage_file(ROOT / "runtime/station/client.blood", ether / "client.blood")
    name = "ether.client.main" if station else "ether.main"
    modules = lower(rt, ether, name, out / "app-ir")
    check(len(modules) == (4 if station else 1), "unreviewed shard layout")
    entry = r"(?m)^define hidden fastcc noundef i8 (@blood\$ether_" + re.escape(name) + r"\$[0-9a-f]{32})\(\) [^{}\n]*\{"
    index, match = single_entry(modules, entry)
    roots["esp_app_main"] = match[1]
    header = 'define dso_local zeroext i8 @esp_app_main() minsize noinline nounwind section ".flash.text" align 2 {'
    app = modules[index]
    modules[index] = app[:match.start()] + header + app[match.end():]
    (out / "globals.ll").write_text(constants(modules, out / "app-ir"))
    if station:
        # Only numbered user modules, including cross-shard Blood monomorphizations.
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
    else:
        (out / "ether.ll").write_text(modules[0])
    loops, = lower(rt, moves, "moves.main", out / "moves-ir")
    (out / "moves.ll").write_text(memory(loops, roots))
    (out / "target.ll").write_text(adapt(standalone["TARGET"], ("16384", "131072")))
    (out / "ram.ld").write_text(adapt(base["ABI"] / "ram.ld",
        ("LENGTH = 64K", "LENGTH = 192K"), ("ram) + 48K,", "ram) + 64K,"), ("ram) + 48K (NOLOAD)", "ram) + 64K (NOLOAD)"),
        (".rodata : ALIGN(4)", ".rodata ORIGIN(ram) + 48K :"), ("== 16K", "== 128K")))
    return roots, pins


def build(upstream, name, station):
    prefix = "station" if station else "network"
    name = name or prefix
    check(re.fullmatch(prefix + r"(?:-[0-9a-z]+)*", name), "invalid output name")
    captured = snapshot(station)
    rt = base["load_retarget"](upstream)
    reference = json.loads((ROOT / "docs/firstlight/provenance.json").read_text())
    check(run("blood", "--version") == reference["blood"], "wrong Blood")
    for tool in TOOLS:
        check(reference["tools"][tool] in run(tool, "--version").splitlines(), f"wrong {tool}")
    out = ROOT / ".local" / name
    out.mkdir(parents=True, exist_ok=False)
    roots, pins = prepare(rt, upstream, out, captured, station)
    src = supervised["SOURCE"]
    inputs = ["_start.ll", "ether.ll", "trap.ll", "moves.ll", "globals.ll", "target.ll"]
    run("llvm-link", *inputs, src / "control.ll", ETHER / "support.ll", "-o", "linked.bc", cwd=out)
    abi(run("opt", "-passes=verify", "-S", "linked.bc", "-o", "-", cwd=out))
    run("opt", "-internalize-public-api-list=" + EXPORTS,
        "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
        "linked.bc", "-S", "-o", "machine.ll", cwd=out)
    # Only statically resolvable calls and returns, no RAM jump tables.
    run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=" + FEATURES, "-target-abi=ilp32",
        "-O2", "--riscv-min-jump-table-entries=65536", "-filetype=obj", "machine.ll", "-o", "machine.o", cwd=out)
    trace = run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined", "--fatal-warnings",
                "--trace", "-T", "ram.ld", "-Map=net.map", "-o", "net.elf", "machine.o", cwd=out)
    check(trace == "machine.o", "unapproved linker input")
    for file in ("machine.o", "net.elf"):
        check(not run("llvm-nm", "-u", file, cwd=out), "unresolved symbol")
    (out / "symbols.txt").write_text(run("llvm-nm", "-n", "-S", "net.elf", cwd=out) + "\n")
    (out / "disassembly.txt").write_text(run("llvm-objdump", "-d", "net.elf", cwd=out) + "\n")
    ledger = inspect(out)
    check(all(digest(p) == sha for p, sha in captured.items()), "source changed during build")
    outputs = [*inputs, "ram.ld", "machine.ll", "machine.o", "symbols.txt", "net.map", "disassembly.txt", "net.elf"]
    outputs.extend(p.name for p in sorted(out.glob("part-*.ll")))
    proof = {
        "scope": ("RV32 offline station" if station else "RV32 offline FIFO probe")
                 + "; no flash image, sockets or radio",
        "blood": reference["blood"], "blood-esp": REV, "retarget_sha256": base["RETARGET_SHA"],
        "tools": {tool: reference["tools"][tool] for tool in TOOLS}, "roots": roots, "upstream": pins,
        "link_trace": [trace], "inputs": {str(p.relative_to(ROOT)): sha for p, sha in captured.items()},
        "sha256": {p: digest(out / p) for p in outputs}, "ledger": ledger,
    }
    (out / "provenance.json").write_text(json.dumps(proof, indent=2) + "\n")
    print(proof["sha256"]["net.elf"], ledger["rx"], ledger["bytes"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("--station", action="store_true", help="build the standalone station policy")
    parser.add_argument("--name", help="fresh network[-tag] or station[-tag] under .local")
    args = parser.parse_args()
    build(args.blood_esp.resolve(), args.name, args.station)
