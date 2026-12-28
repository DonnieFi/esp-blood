"""Exercise the offline Blood supervisor: python3 -B tests/health_rv32.py "$BE"."""
import argparse
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory

import unicorn as uc
from elftools.elf.elffile import ELFFile
from runtime_rv32 import ROOT, check, machine
from unicorn import riscv_const as rv

WAIT, SERVICE, DENY, READ = range(4)
ENTRY = """
.section .text.start,"ax",@progbits
.global _start, done, health_next
_start:
    la sp, __stack_top
    call esp_app_main
done: j done
health_next: ret
.section .stack,"aw",@nobits
.space 16384
"""


def build(upstream, out):
    spec = importlib.util.spec_from_file_location("lowering", ROOT / "tooling/build-firstlight.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    b.ENTRY = "healthprobe.main"
    b.MMIO = {"health_next"}  # Exact app.o import list: scripted exchange only.
    check(b.run("blood", "--version").startswith("blood 0.0.25 "), "need Blood 0.0.25")
    rt = b.load_retarget(upstream)
    front = out / "ir"
    b.run("blood", "build", b.ENTRY, "--release", "--emit", "ir", "--target",
          "wasm32-unknown-unknown", "-o", front, cwd=ROOT / "runtime/health")
    b.lower(front, out, rt)
    (out / "entry.s").write_text(ENTRY)
    b.run("llvm-mc", "-triple=riscv32-unknown-none-elf", "-mattr=" + b.FEATURES,
          "-filetype=obj", "entry.s", "-o", "entry.o", cwd=out)
    trace = b.run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                  "--fatal-warnings", "--trace", "-T", ROOT / "firmware/firstlight-abi/ram.ld",
                  "entry.o", "app.o", "-o", "health.elf", cwd=out)
    check(trace.splitlines() == ["entry.o", "app.o"], f"unexpected link inputs: {trace}")
    check(not b.run("llvm-nm", "-u", "health.elf", cwd=out), "unresolved symbols")
    return out / "health.elf"


def trial(elf, *steps):
    cpu = machine(elf)
    sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    inputs = []
    expected = [DENY]
    for result, request in steps:
        inputs.extend(request)
        expected.extend([READ] * (len(request) - 1))
        expected.append(result)
    pending = iter(inputs)
    replies = []

    def exchange(m, pc, size, data):
        replies.append(m.reg_read(rv.UC_RISCV_REG_A0))
        m.reg_write(rv.UC_RISCV_REG_A0, next(pending, 0))  # zero terminates

    cpu.hook_add(uc.UC_HOOK_CODE, exchange, begin=sym["health_next"], end=sym["health_next"])
    cpu.emu_start(elf["e_entry"], sym["done"], count=20000, timeout=1_000_000)
    check(cpu.reg_read(rv.UC_RISCV_REG_PC) == sym["done"], "did not return")
    check(cpu.reg_read(rv.UC_RISCV_REG_SP) == sym["__stack_top"], "unbalanced stack")
    check(cpu.reg_read(rv.UC_RISCV_REG_A0) == 0, "protocol failed or exhausted")
    check(replies == expected, f"{steps}: got {replies}, expected {expected}")


def handoff(tick=100, scheduler=7, worker=19, *, faults=0, status=7, remaining=10,
            period=3, deadline=5):
    return 1, tick, scheduler, worker, faults, status, remaining, period, deadline


def poll(tick, scheduler, worker, faults=0):
    return 2, tick, scheduler, worker, faults


def exercise(elf):
    trial(elf, (DENY, poll(103, 8, 20)))
    for bad in (handoff(status=0), handoff(status=6), handoff(status=5), handoff(status=3),
                handoff(status=15), handoff(faults=1), handoff(remaining=0),
                handoff(period=0), handoff(period=5), handoff(deadline=10),
                handoff(remaining=0x80000000), handoff(tick=0xfffffff6)):
        trial(elf, (WAIT, handoff()), (DENY, bad), (DENY, poll(103, 8, 20)))

    # Both sources must advance again after each service; no renewal of the hard budget.
    trial(elf, (WAIT, handoff()), (WAIT, poll(101, 8, 19)), (WAIT, poll(102, 8, 20)),
          (WAIT, poll(103, 8, 20)), (SERVICE, poll(104, 9, 20)),
          (WAIT, poll(105, 10, 21)), (WAIT, poll(106, 11, 22)), (SERVICE, poll(107, 11, 23)),
          (DENY, poll(110, 12, 24)))

    # The first decision consumes both credits. Partial/replayed progress buys no time.
    trial(elf, (WAIT, handoff()), (SERVICE, poll(103, 8, 20)),
          (WAIT, poll(106, 9, 20)), (WAIT, poll(107, 9, 20)), (DENY, poll(108, 9, 21)))

    # Busy worker, stalled scheduler. Even full progress exactly at expiry is too late.
    trial(elf, (WAIT, handoff()), (WAIT, poll(103, 7, 20)), (WAIT, poll(104, 7, 21)),
          (DENY, poll(105, 8, 22)), (DENY, poll(106, 9, 23)),
          (WAIT, handoff(107, 9, 23)), (WAIT, poll(110, 10, 23)), (SERVICE, poll(111, 10, 24)))

    # Frozen/reversed clock, stale counters, fault concurrent with progress, late poll.
    for bad in (poll(102, 9, 20), poll(101, 9, 20), poll(103, 7, 20), poll(103, 9, 18),
                poll(103, 9, 20, 0x80000000), poll(106, 9, 20)):
        trial(elf, (WAIT, handoff()), (WAIT, poll(102, 8, 19)),
              (DENY, bad), (DENY, poll(104, 10, 21)))

    trial(elf, (WAIT, handoff(0xfffffff5)), (SERVICE, poll(0xfffffff8, 8, 20)),
          (DENY, poll(0, 9, 21)))
    print("RV32 supervisor: handoff, progress, deadlines, clock, faults and reinit passed")
    print("Link inputs: entry.o, app.o; no unresolved symbols")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    args = parser.parse_args()
    (ROOT / ".local").mkdir(exist_ok=True)
    with (
        TemporaryDirectory(dir=ROOT / ".local") as out,
        build(args.blood_esp.resolve(), Path(out)).open("rb") as stream,
    ):
        exercise(ELFFile(stream))
