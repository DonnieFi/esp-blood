"""Compile Blood roots to one standalone SRAM ELF; no ESP image output."""
import argparse
import json
import re
import runpy
from pathlib import Path

base = runpy.run_path(str(Path(__file__).with_name("build-firstlight.py")))
ROOT, APP, ABI = base["ROOT"], base["APP"], base["ABI"]
run, check, digest = base["run"], base["check"], base["digest"]
FEATURES = base["FEATURES"]
MACHINE = ROOT / "firmware/firstlight-machine"
TARGET = MACHINE / "target.ll"
ROOTS = (
    ("machine.main", "_start", ".text.start", 2),
    ("firstlight.main", "esp_app_main", ".flash.text", 2),
    ("machine.fault.main", "trap", ".iram1.text", 256),
)


def compile_root(rt, out, entry, name, section, align):
    front = out / entry
    run("blood", "build", entry, "--release", "--emit", "ir", "--target",
        "wasm32-unknown-unknown", "-o", front, cwd=APP if entry == "firstlight.main" else MACHINE)
    # Only the user shard. No host bootstrap, entry wrapper, library or runtime.
    shard, = (p for p in front.glob("*-shard_*.ll")
              if re.fullmatch(r"[0-9]+-shard_[0-9]+\.ll", p.name))
    ir, _, _ = rt.retarget_blood_shard(
        shard.read_text(), is_user_shard=True, tiering="flash", iram_patterns=[],
        flash_patterns=[], noinline_patterns=[], hot_funcs=[], cold_funcs=[],
        target_features=FEATURES, force_all_minsize=True)
    # Give each machine root a zero-extending ILP32 ABI. The guarded body's
    # internal call instead matches Blood's plain i8 service signature. Never
    # call a fastcc function through the machine ABI or add a wrapper.
    root = re.escape(entry.split(".")[0] + "_" + entry)
    pattern = rf"(?m)^define hidden fastcc noundef i8 (@blood\${root}\$[0-9a-f]{{32}})\(\) [^{{\n]*\{{"
    match, = re.finditer(pattern, ir)
    if name in ("firstlight_body", "claimed_body"):
        result, policy = "i8", "alwaysinline"
    else:
        result, policy = "zeroext i8", "noinline"
    definition = (f'define dso_local {result} @{name}() minsize {policy} nounwind '
                  f'section "{section}" align {align} {{')
    (out / f"{name}.ll").write_text(ir[:match.start()] + definition + ir[match.end():])
    return match[1]


def audit(ir, assembly):
    # The handoff deliberately has no live-out values. Fail closed if LLVM
    # inserts a spill, moves a PC boundary, or adds work after the call.
    check(ir.count("asm sideeffect") == 7 and ir.count(" volatile ") == 2 and
          "load volatile i32" in ir and "store volatile i32" in ir,
          "unexpected inline operations or missing volatile MMIO")
    rows = {}
    for line in assembly.splitlines():
        if match := re.fullmatch(r"([0-9a-f]+):\s+[0-9a-f]+\s+(.+)", line):
            rows[int(match[1], 16)] = " ".join(match[2].split())
    trap, = re.findall(r"(?m)^([0-9a-f]+) <trap>:$", assembly)
    vector = int(trap, 16)
    check(vector % 256 == 0, "misaligned trap")
    allowed = {
        "addi", "and", "andi", "auipc", "beqz", "bgeu", "bgez", "bltu", "bltz", "bne", "bnez",
        "j", "jalr", "jr", "lbu", "li", "lui", "lw", "mv", "not", "or", "ret", "sb", "seqz",
        "slli", "sltiu", "sltu", "snez", "srai", "srli", "sub", "sw", "xor", "xori",
    }
    for pc, op in rows.items():
        if 0x40800026 <= pc < vector:
            check(op.split()[0] in allowed, f"unexpected application instruction at {pc:#x}: {op}")
    high = (vector + 2048) >> 12
    low = vector - (high << 12)
    expected = {
        0: "csrci mstatus, 0x8", 4: "csrw mie, zero", 8: f"lui a0, {high:#x}",
        12: f"addi a0, a0, {low:#x}", 16: "csrw mtvec, a0",
        20: "lui sp, 0x40810", 24: "jal 0x40800026 <esp_app_main>",
        28: "j 0x4080001c <park>", 30: "lw a0, 0x0(a0)", 32: "ret",
        34: "sw a1, 0x0(a0)", 36: "ret",
    }
    check({pc - 0x40800000: op for pc, op in rows.items() if pc < 0x40800026}
          == expected, "unexpected pre-stack, transfer, park or MMIO instructions")
    check({pc - vector: op for pc, op in rows.items() if pc >= vector} == {
        0: "csrr t0, mcause", 4: "csrr t1, mepc", 8: "csrr t2, mtval",
        12: f"j {vector + 12:#x} <fault_park>",
    }, "unexpected trap instructions")


def build(upstream, name, mode):
    check(re.fullmatch(r"standalone(?:-[0-9a-z]+)*", name), "invalid output name")
    rt = base["load_retarget"](upstream)
    reference = json.loads((ROOT / "docs/firstlight/provenance.json").read_text())
    check(run("blood", "--version") == reference["blood"], "wrong Blood build")
    tools = ("llvm-link", "opt", "llc", "llvm-nm", "ld.lld", "llvm-objdump")
    for tool in tools:
        check(reference["tools"][tool] in run(tool, "--version").splitlines(), f"wrong {tool}")
    out = ROOT / ".local" / name
    out.mkdir(parents=True, exist_ok=False)
    entries = list(ROOTS)
    if mode:
        entries[1:2] = [
            (f"machine.{mode}.main", "esp_app_main", ".flash.text", 2),
            ("firstlight.main", "firstlight_body", ".flash.text", 2),
        ]
    if mode == "timer":
        entries.insert(2, ("machine.claim.main", "claimed_body", ".flash.text", 2))
    roots = {r[1]: compile_root(rt, out, *r) for r in entries}
    inputs = [f"{s}.ll" for s in roots]
    run("llvm-link", *inputs, TARGET, "-o", "linked.bc", cwd=out)
    exports = [*(r[1] for r in ROOTS), "stack", *sorted(base["MMIO"])]
    run("opt", "-internalize-public-api-list=" + ",".join(exports),
        "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
        "linked.bc", "-S", "-o", "machine.ll", cwd=out)
    run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=" + FEATURES,
        "-target-abi=ilp32", "-O2", "-filetype=obj", "machine.ll",
        "-o", "machine.o", cwd=out)
    check(not run("llvm-nm", "-u", "machine.o", cwd=out), "unexpected machine imports")
    elf = "standalone.elf"
    trace = run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                "--fatal-warnings", "--trace", "-T", ABI / "ram.ld",
                "-Map=standalone.map", "machine.o", "-o", elf, cwd=out)
    check(trace == "machine.o", f"unexpected link inputs: {trace}")
    check(not run("llvm-nm", "-u", elf, cwd=out), "unresolved symbols")
    (out / "symbols.txt").write_text(run("llvm-nm", "-n", "-S", elf, cwd=out) + "\n")
    assembly = run("llvm-objdump", "-d", elf, cwd=out)
    audit((out / "machine.ll").read_text(), assembly)
    (out / "disassembly.txt").write_text(assembly + "\n")
    sources = [*sorted(APP.glob("*.blood")), *sorted(MACHINE.glob("*.blood")), TARGET,
               ABI / "ram.ld", Path(base["__file__"]), Path(__file__).resolve()]
    outputs = [*inputs, "machine.ll", "machine.o", "symbols.txt", "standalone.map",
               "disassembly.txt", elf]
    proof = {
        "scope": "RV32 SRAM simulation; inline CSR and handoff instructions; not a boot image",
        "guard_boot": mode == "guard", "boot_mode": mode or "reference",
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
    parser.add_argument("--name", default="standalone", help="fresh standalone[-tag] under .local")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--guard-boot", dest="mode", action="store_const", const="guard",
                       help="require an input-only GPIO9 handoff")
    modes.add_argument("--claim-boot", dest="mode", action="store_const", const="claim",
                       help="simulate acquiring the exact GPIO9 reset route")
    modes.add_argument("--timer-boot", dest="mode", action="store_const", const="timer",
                       help="qualify SYSTIMER before attempting the simulated GPIO9 claim")
    args = parser.parse_args()
    build(args.blood_esp.resolve(), args.name, args.mode)
