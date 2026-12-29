"""M0: link one Blood function at a synthetic address. No board image or serial I/O."""
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

if not os.environ.get("ESP_LLVM"):
    raise SystemExit("Set ESP_LLVM to the Espressif bin directory")
SOURCE = Path(__file__).resolve().with_name("lxprobe")
ESP = Path(os.environ["ESP_LLVM"]).resolve()
GNU = "xtensa-lx106-elf-"
BLOOD = "blood 0.0.26 (#9278c48e, store vintage #33f2e756)"
SPAN = "762b0785d7b8d695e900e7b214daf077a3bd99845e7f3d4fa36b4aeae1e22f21"


def require(ok, reason):
    if not ok:
        raise SystemExit(reason)


def run(*args, cwd=None, source=None):
    result = subprocess.run(args, cwd=cwd, input=source, text=True, capture_output=True, check=False)
    # Some llc builds accept an unknown CPU with exit status zero.
    if result.returncode or result.stderr:
        raise SystemExit(f"{args}: exit {result.returncode}\n{result.stderr}{result.stdout}")
    return result.stdout.strip()


def check_versions():
    require(run("blood", "--version") == BLOOD, "Need " + BLOOD)
    for tool in ("opt", "llvm-as"):
        require("LLVM version 19.1.7" in run(tool, "--version"), f"Need {tool} 19.1.7")
    require("esp-22.1.4_20260825" in run(ESP / "clang", "--version"), "Wrong Espressif Clang")
    require("Espressif LLVM version 22.1.4" in run(ESP / "llc", "--version"), "Wrong Espressif llc")
    for tool in ("ld", "nm", "objdump"):
        require("2.44-3+6+b2" in run(GNU + tool, "--version"), f"Wrong LX106 {tool}")


def target_headers():
    cc = (ESP / "clang", "-cc1", "-triple", "xtensa-esp-unknown-elf", "-target-cpu",
          "esp8266", "-x", "c", os.devnull)
    macros = run(*cc, "-dM", "-E").splitlines()
    for key in ("__XTENSA_EL__ 1", "__XTENSA_CALL0_ABI__ 1",
                 "__XCHAL_HAVE_WINDOWED 0", "__SIZEOF_POINTER__ 4"):
        require("#define " + key in macros, "Unexpected target: " + key)
    # Ask the vendor frontend for the layout of an empty translation unit.
    layout = run(*cc, "-emit-llvm", "-o", "-")
    targets = [line for line in layout.splitlines() if line.startswith("target ")]
    require(len(targets) == 2 and targets[1] == 'target triple = "xtensa-esp-unknown-elf"',
            "Unexpected target headers")
    return targets


def lower(text):
    # Keep the original function name and body. Only expose this leaf at the
    # default machine ABI, without Blood's Wasm #0 CPU/feature attributes.
    match, = re.finditer(
        r"^define internal fastcc noundef i32 @(blood\$lxprobe_lxprobe\.fold\$[0-9a-f]{32})"
        r"\(i32 noundef %arg_0\)[^\n]* #0 \{\n[^{}]*^\}", text, re.MULTILINE)
    fn = match[0].replace("internal fastcc ", "dso_local ").replace(" #0 {", " {")
    targets = target_headers()
    Path("probe.ll").write_text("\n".join(['source_filename = "lxprobe"', *targets, fn, ""]))
    return match[1]


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    os.chdir(out)
    check_versions()
    cmd = ("blood", "build", "lxprobe.main", "--release")
    run(*cmd, "-o", out / "host", cwd=SOURCE)
    run(out / "host")
    run(*cmd, "--emit", "ir", "--target", "wasm32-unknown-unknown", "-o", out / "ir", cwd=SOURCE)
    shard, = (p for p in Path("ir").iterdir() if re.fullmatch(r"\d+-shard_\d+\.ll", p.name))
    symbol = lower(shard.read_text())
    run("opt", "-passes=verify,default<Oz>,verify", "-S", "probe.ll", "-o", "small.ll")
    run("llvm-as", "small.ll", "-o", "small.bc")
    codegen = (ESP / "llc", "-march=xtensa", "-mcpu=esp8266", "-mattr=-windowed",
               "-O2", "-filetype=obj")
    run(*codegen, "small.ll", "-o", "probe.o")
    run(*codegen, "small.bc", "-o", "via-bc.o")
    require(Path("probe.o").read_bytes() == Path("via-bc.o").read_bytes(), "Bitcode path differs")
    trace = run(GNU + "ld", "--trace", "--no-undefined", "--fatal-warnings", "--no-relax",
                "-Ttext=0x1000", "-e", symbol, "-Map=smoke.map", "-o", "smoke.elf", "probe.o")
    require(trace == "probe.o" and not run(GNU + "nm", "-u", "smoke.elf"), "Unexpected link")
    symbols = run(GNU + "nm", "-n", "-S", "smoke.elf")
    require(f"00001004 0000000e T {symbol}" in symbols.splitlines(), "Unexpected Blood range")
    Path("symbols.txt").write_text(symbols + "\n")
    dis = run(GNU + "objdump", "-d", "--start-address=0x1004", "--stop-address=0x1012", "smoke.elf")
    Path("disassembly.txt").write_text(dis + "\n")
    ops = re.findall(r"^\s*[0-9a-f]+:\s+[0-9a-f]+\s+(\S+)", dis, re.MULTILINE)
    require(ops == ["srli", "xor", "l32r", "xor", "ret.n"], "Unexpected LX106 instructions")
    run(GNU + "objcopy", "-O", "binary", "-j", ".text", "smoke.elf", "span.bin")
    for name in ("probe.o", "smoke.elf", "span.bin"):
        data = Path(name).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if name == "span.bin":
            require(len(data) == 18 and digest == SPAN, "Changed relocated literal or code")
        print(digest, name, len(data))
    print(dis)


if __name__ == "__main__":
    require(len(sys.argv) == 2, "usage: python3 tooling/probe_lx106.py NEW_OUTPUT_DIRECTORY")
    build(Path(sys.argv[1]).resolve())
