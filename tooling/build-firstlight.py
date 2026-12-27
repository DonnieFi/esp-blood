"""Make an offline SRAM ELF, not an ESP image. No C, ROM or SDK link inputs."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "firmware/firstlight"
ABI = ROOT / "firmware/firstlight-abi"
REV = "39098ca5f6d9c5b92ae1b49b77b263cda110ee06"
RETARGET_SHA = "0d86272e5f1cdc08a6e470d39d2eec2ae38d532c360bf6544883d4a911279141"
FEATURES = "+m,+a,+c,+zicsr,+zifencei"
ENTRY = "firstlight.main"
MMIO = {"esp_mmio_read32", "esp_mmio_write32"}


def check(ok, detail):
    if not ok:
        raise RuntimeError(detail)


def run(*args, cwd=ROOT):
    return subprocess.run(args, cwd=cwd, text=True, stdout=subprocess.PIPE,
                          check=True).stdout.strip()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_retarget(upstream):
    # Import just these transformation functions. Never call the upstream builder:
    # even a non-Wi-Fi build links C before whole-program optimization.
    check(run("git", "rev-parse", "HEAD", cwd=upstream) == REV, "wrong blood-esp HEAD")
    path = upstream / "compiler/ir_pipeline/retarget_rv32.py"
    check(digest(path) == RETARGET_SHA, "retargeter differs from pinned source")
    spec = importlib.util.spec_from_file_location("firstlight_retarget", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    exec(compile(path.read_bytes(), str(path), "exec"), mod.__dict__)
    return mod


def lower(front, out, rt):
    # Positive list: user code and a generated entry wrapper only. In particular
    # omit -rt.ll, host bootstrap, stdlib, glue and external object files.
    entry, = front.glob("*-entry.ll")
    sym, wrapper = rt.extract_entry_symbol_and_data(entry.read_text(), entry=ENTRY)
    (out / "entry.ll").write_text(wrapper)
    inputs = ["entry.ll"]
    for path in sorted(front.glob("*-shard_*.ll")):
        if not re.fullmatch(r"[0-9]+-shard_[0-9]+\.ll", path.name):
            continue
        ir, bounds, overflow = rt.retarget_blood_shard(
            path.read_text(), is_user_shard=True, tiering="flash", iram_patterns=[],
            flash_patterns=[], noinline_patterns=[], hot_funcs=[], cold_funcs=[],
            target_features=FEATURES, force_all_minsize=True)
        (out / path.name).write_text(ir)
        inputs.append(path.name)
    check(len(inputs) > 1, "no user shards found")
    run("llvm-link", *inputs, "-o", "linked.bc", cwd=out)
    run("opt", "-internalize-public-api-list=esp_app_main",
        "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
        "linked.bc", "-S", "-o", "firstlight.ll", cwd=out)
    run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=" + FEATURES,
        "-target-abi=ilp32", "-O2", "-filetype=obj", "firstlight.ll",
        "-o", "app.o", cwd=out)
    undef = set(run("llvm-nm", "--just-symbol-name", "-u", "app.o", cwd=out).split())
    check(undef == MMIO, f"unexpected app imports: {sorted(undef)}")
    return sym, inputs


def build(upstream, name):
    check(re.fullmatch(r"firstlight(?:-[0-9a-z]+)*", name), "invalid output name")
    out = ROOT / ".local" / name
    rt = load_retarget(upstream)
    version = run("blood", "--version")
    check(version.startswith("blood 0.0.25 "), "need Blood 0.0.25")
    tools = {}
    for tool in ("llvm-link", "opt", "llc", "llvm-mc", "ld.lld", "llvm-nm", "llvm-objdump"):
        match = re.search(r"(?m)^.*(?:LLVM version|LLD) 19\.1\.7(?: |$).*$", run(tool, "--version"))
        check(match, f"need LLVM/LLD 19.1.7 for {tool}")
        tools[tool] = match[0]
    out.mkdir(parents=True, exist_ok=False)
    front = out / "ir"
    run("blood", "build", ENTRY, "--release", "--emit", "ir", "--target",
        "wasm32-unknown-unknown", "-o", front, cwd=APP)
    sym, inputs = lower(front, out, rt)
    run("llvm-mc", "-triple=riscv32-unknown-none-elf", "-mattr=" + FEATURES,
        "-filetype=obj", ABI / "entry.s", "-o", "entry.o", cwd=out)
    # Only local objects created in this fresh directory. --trace records every
    # actual linker input, including an accidental INPUT() from a linker script.
    trace = run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                "--fatal-warnings", "--trace", "-T", ABI / "ram.ld",
                "-Map=firstlight.map", "entry.o", "app.o", "-o", "firstlight.elf", cwd=out)
    check(trace.splitlines() == ["entry.o", "app.o"], f"unexpected linker inputs: {trace}")
    elf = "firstlight.elf"
    check(not run("llvm-nm", "-u", elf, cwd=out), "unresolved ELF symbols")
    symbols = run("llvm-nm", "-n", "-S", elf, cwd=out)
    (out / "symbols.txt").write_text(symbols + "\n")
    check(sym.lstrip("@") in symbols, "missing Blood entry")
    (out / "disassembly.txt").write_text(run("llvm-objdump", "-d", elf, cwd=out) + "\n")
    src = [*sorted(APP.glob("*.blood")), ABI / "entry.s", ABI / "ram.ld", Path(__file__).resolve()]
    manifest = {
        "scope": "RV32 SRAM simulation only; not a boot image",
        "blood": version, "tools": tools, "blood-esp": REV,
        "retarget_sha256": RETARGET_SHA, "generated_entry": sym,
        "inputs": {str(p.relative_to(ROOT)): digest(p) for p in src},
        "link_trace": trace.splitlines(), "application_imports": sorted(MMIO),
        "sha256": {p: digest(out / p) for p in
                   [*inputs, "firstlight.ll", "app.o", "entry.o", "symbols.txt",
                    "firstlight.map", "disassembly.txt", elf]},
    }
    (out / "provenance.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(elf, manifest["sha256"][elf], "linked:", ", ".join(trace.splitlines()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("--name", default="firstlight", help="fresh firstlight[-tag] under .local")
    args = parser.parse_args()
    build(args.blood_esp.resolve(), args.name)
