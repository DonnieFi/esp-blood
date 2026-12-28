"""Build a fresh C-runtime-free RV32 supervision probe. No flash image."""
import argparse
import json
import re
import runpy
from shutil import copyfile
from pathlib import Path

standalone = runpy.run_path(str(Path(__file__).with_name("build-standalone.py")))
base = standalone["base"]
ROOT, ABI, FEATURES = base["ROOT"], base["ABI"], base["FEATURES"]
run, check, digest = base["run"], base["check"], base["digest"]
SOURCE = ROOT / "firmware/supervised"
MACHINE = standalone["MACHINE"]
TARGETS = [MACHINE / "target.ll", SOURCE / "control.ll"]


def lower(rt, out, entry, symbol, section):
    """Accept only the requested zero-argument Blood root in one user shard."""
    front = out / entry
    run("blood", "build", entry, "--release", "--emit", "ir", "--target",
        "wasm32-unknown-unknown", "-o", front, cwd=out / "source")
    shard, = (p for p in front.glob("*-shard_*.ll")
              if re.fullmatch(r"[0-9]+-shard_[0-9]+\.ll", p.name))
    ir, _, _ = rt.retarget_blood_shard(
        shard.read_text(), is_user_shard=True, tiering="flash", iram_patterns=[],
        flash_patterns=[], noinline_patterns=[], hot_funcs=[], cold_funcs=[],
        target_features=FEATURES, force_all_minsize=True)
    root = re.escape("supervised_" + entry)
    pattern = rf"(?m)^define hidden fastcc noundef i8 (@blood\${root}\$[0-9a-f]{{32}})\(\) [^{{\n]*\{{"
    match, = re.finditer(pattern, ir)
    definition = (f'define dso_local zeroext i8 @{symbol}() minsize noinline nounwind '
                  f'section "{section}" align 2 {{')
    (out / f"{symbol}.ll").write_text(ir[:match.start()] + definition + ir[match.end():])
    return match[1]


def audit(ir, assembly):
    """Check the complete stackless prefix, IRQ reads and terminal trap."""
    rows = {}
    for line in assembly.splitlines():
        if m := re.fullmatch(r"([0-9a-f]+):\s+([0-9a-f]+)\s+(.+)", line):
            rows[int(m[1], 16)] = " ".join(m[3].split())
    vector, = (int(a, 16) for a in re.findall(r"(?m)^([0-9a-f]+) <trap>:$", assembly))
    check(vector % 256 == 0 and 0x40800034 < vector < 0x4080C000, "bad vector")
    hi = (vector + 2048) >> 12
    lo = vector - (hi << 12)
    start = {
        0: "csrci mstatus, 0x8", 4: "csrw mie, zero", 8: "fence.i",
        12: f"lui a0, {hi:#x}", 16: f"addi a0, a0, {lo:#x}",
        20: "csrw mtvec, a0", 24: "csrr a1, mtvec",
        28: "bne a1, a0, 0x4080002a <park+0x2>", 32: "lui sp, 0x40810",
        36: "jal 0x40800034 <esp_app_main>", 40: "j 0x40800028 <park>",
        42: "j 0x4080002a <park+0x2>", 44: "lw a0, 0x0(a0)", 46: "ret",
        48: "sw a1, 0x0(a0)", 50: "ret",
    }
    check({a - 0x40800000: op for a, op in rows.items() if a < 0x40800034} == start,
          "entry, stack, vector check, MMIO or transfer changed")
    check({a - vector: op for a, op in rows.items() if a >= vector} == {
        0: "csrr t0, mcause", 4: "csrr t1, mepc", 8: "csrr t2, mtval",
        12: f"j {vector + 12:#x} <fault_park>",
    }, "unexpected trap instructions")
    check(ir.count("asm sideeffect") == 13 and ir.count(" volatile ") == 2
          and "load volatile i32" in ir and "store volatile i32" in ir,
          "unexpected machine primitives")
    body = [op for a, op in rows.items() if 0x40800034 <= a < vector]
    machine = [op for op in body if op.startswith(("csr", "fence"))]
    check(machine == ["csrr a0, mstatus", "csrr a0, mie", "csrr a0, mtvec", "csrr a0, mip"],
          "unexpected CSR sequence")
    check(not any(re.search(r"\b(gp|tp|ecall|ebreak|mret|wfi)\b", op) for op in body),
          "runtime-dependent instruction")


def build(upstream, name, probe):
    check(re.fullmatch(r"supervised(?:-[0-9a-z]+)*", name), "invalid output name")
    rt = base["load_retarget"](upstream)
    reference = json.loads((ROOT / "docs/firstlight/provenance.json").read_text())
    check(run("blood", "--version") == reference["blood"], "wrong Blood build")
    tools = ("llvm-link", "opt", "llc", "llvm-nm", "ld.lld", "llvm-objdump")
    for tool in tools:
        check(reference["tools"][tool] in run(tool, "--version").splitlines(), f"wrong {tool}")
    out = ROOT / ".local" / name
    out.mkdir(parents=True, exist_ok=False)
    # Compile the same policy sources with exactly one reviewed Blood root.
    module = out / "source"
    module.mkdir()
    inputs_blood = sorted(SOURCE.glob("*.blood"))
    for path in inputs_blood:
        copyfile(path, module / path.name)
    entry = SOURCE / "probes" / f"{probe}.blood"
    copyfile(entry, module / "entry.blood")
    roots = {
        "_start": lower(rt, out, "supervised.reset.main", "_start", ".text.start"),
        "esp_app_main": lower(rt, out, "supervised.main", "esp_app_main", ".flash.text"),
        "trap": standalone["compile_root"](rt, out, *standalone["ROOTS"][2]),
    }
    inputs = [f"{s}.ll" for s in roots]
    run("llvm-link", *inputs, *TARGETS, "-o", "linked.bc", cwd=out)
    exports = [*roots, "stack", *sorted(base["MMIO"])]
    run("opt", "-internalize-public-api-list=" + ",".join(exports),
        "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
        "linked.bc", "-S", "-o", "machine.ll", cwd=out)
    run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=" + FEATURES,
        "-target-abi=ilp32", "-O2", "-filetype=obj", "machine.ll",
        "-o", "machine.o", cwd=out)
    elf = "supervised.elf"
    trace = run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                "--fatal-warnings", "--trace", "-T", ABI / "ram.ld",
                "-Map=supervised.map", "machine.o", "-o", elf, cwd=out)
    check(trace == "machine.o", f"unexpected link inputs: {trace}")
    for obj in ("machine.o", elf):
        check(not run("llvm-nm", "-u", obj, cwd=out), f"unexpected imports: {obj}")
    (out / "symbols.txt").write_text(run("llvm-nm", "-n", "-S", elf, cwd=out) + "\n")
    assembly = run("llvm-objdump", "-d", elf, cwd=out)
    audit((out / "machine.ll").read_text(), assembly)
    (out / "disassembly.txt").write_text(assembly + "\n")
    sources = [*inputs_blood, entry, *sorted(MACHINE.glob("*.blood")), *TARGETS,
               ABI / "ram.ld", Path(base["__file__"]), Path(standalone["__file__"]),
               Path(__file__).resolve()]
    outputs = [*inputs, "machine.ll", "machine.o", "symbols.txt", "supervised.map",
               "disassembly.txt", elf]
    proof = {
        "scope": "supervised machine probe; simulation only", "probe": probe,
        "blood": reference["blood"], "blood-esp": base["REV"],
        "tools": {tool: reference["tools"][tool] for tool in tools},
        "retarget_sha256": base["RETARGET_SHA"], "roots": roots, "link_trace": [trace],
        "inputs": {str(p.relative_to(ROOT)): digest(p) for p in sources},
        "sha256": {p: digest(out / p) for p in outputs},
    }
    (out / "provenance.json").write_text(json.dumps(proof, indent=2) + "\n")
    print(elf, proof["sha256"][elf], "linked:", trace)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("--name", default="supervised", help="fresh supervised[-tag] under .local")
    parser.add_argument("--probe", choices=("cpu", "clock", "watch", "pins", "tx", "pace", "session"), default="cpu")
    args = parser.parse_args()
    build(args.blood_esp.resolve(), args.name, args.probe)
