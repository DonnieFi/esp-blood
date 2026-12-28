"""Build and execute the offline clock/trap probe: python3 tests/runtime_rv32.py "$BE"."""
import argparse
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory

import unicorn as uc
from elftools.elf.elffile import ELFFile
from unicorn import riscv_const as rv

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "runtime"
WORD = 1 << 32
TIMER = 0x80000007
MTIE, MEIE, MIE = 0x80, 0x800, 8


def check(condition, reason):
    if not condition:
        raise AssertionError(reason)


def build(upstream, out):
    # Configure a private instance of the pinned shard lowerer. Do not invoke
    # the First Light build or use any of its application sources or artifacts.
    spec = importlib.util.spec_from_file_location("lowering", ROOT / "tooling/build-firstlight.py")
    lowering = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lowering)
    lowering.ENTRY = "clockprobe.main"
    lowering.MMIO = {"cycle_hi", "cycle_lo"}  # exact allowed imports of app.o
    rt = lowering.load_retarget(upstream)
    run = lowering.run
    front = out / "ir"
    run("blood", "build", lowering.ENTRY, "--release", "--emit", "ir", "--target",
        "wasm32-unknown-unknown", "-o", front, cwd=SOURCE)
    lowering.lower(front, out, rt)
    run("llvm-mc", "-triple=riscv32-unknown-none-elf", "-mattr=" + lowering.FEATURES,
        "-filetype=obj", SOURCE / "entry.s", "-o", "entry.o", cwd=out)
    trace = run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                "--fatal-warnings", "--trace", "-T", ROOT / "firmware/firstlight-abi/ram.ld",
                "entry.o", "app.o", "-o", "probe.elf", cwd=out)
    check(trace.splitlines() == ["entry.o", "app.o"], f"unexpected link inputs: {trace}")
    check(not run("llvm-nm", "-u", "probe.elf", cwd=out), "unresolved symbols")
    return out / "probe.elf"


def machine(elf):
    cpu = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
    # No peripheral or ROM mappings, including watchdog registers.
    for name, flags in ((".text", uc.UC_PROT_EXEC), (".stack", uc.UC_PROT_WRITE)):
        section = elf.get_section_by_name(name)
        cpu.mem_map(section["sh_addr"], (section["sh_size"] + 4095) & ~4095,
                    uc.UC_PROT_READ | flags)
    code = elf.get_section_by_name(".text")
    cpu.mem_write(code["sh_addr"], code.data())
    cpu.reg_write(rv.UC_RISCV_REG_MIE, MEIE)  # unrelated enable must survive
    return cpu


def trial(elf, sym, samples, *, result=0, cause=None):
    cpu = machine(elf)
    # Substitute scripted values at RET, after each 4-byte CSR read executes.
    hi, lo = sym["cycle_hi"] + 4, sym["cycle_lo"] + 4
    reads = []
    for sample in samples:
        before, after = sample if isinstance(sample, tuple) else (sample, sample)
        reads.extend(((hi, before >> 32), (lo, after % WORD), (hi, after >> 32)))

    def registers():
        return [cpu.reg_read(rv.UC_RISCV_REG_X0 + i) for i in range(1, 32)]

    index = 0
    saved = None
    resumed = False

    def step(m, pc, size, data):
        nonlocal index, saved, resumed
        if pc in (hi, lo):
            check(index < len(reads) and reads[index][0] == pc, f"unexpected read {index}")
            m.reg_write(rv.UC_RISCV_REG_A0, reads[index][1])
            index += 1
        if cause is not None and index == 4 and pc == sym["cycle_lo"]:
            if saved is None:
                # Model hardware trap entry between high and low. Execute the
                # installed vector, dispatch, save/restore and MRET in RV32.
                # Both caller-saved temporaries must survive, even when neither
                # initially holds the timer mask or the cause.
                m.reg_write(rv.UC_RISCV_REG_T0, 0x1234)
                m.reg_write(rv.UC_RISCV_REG_T1, 0x5678)
                saved = registers()
                status = m.reg_read(rv.UC_RISCV_REG_MSTATUS)
                check(status & MIE and m.reg_read(rv.UC_RISCV_REG_MIE) == MEIE | MTIE,
                      "interrupts not enabled")
                m.reg_write(rv.UC_RISCV_REG_MEPC, pc)
                m.reg_write(rv.UC_RISCV_REG_MCAUSE, cause)
                m.reg_write(rv.UC_RISCV_REG_MSTATUS, (status & ~MIE) | 0x1880)  # MPP=M, MPIE=1
                m.reg_write(rv.UC_RISCV_REG_PC, m.reg_read(rv.UC_RISCV_REG_MTVEC))
            else:
                check(registers() == saved and m.reg_read(rv.UC_RISCV_REG_MSTATUS) & MIE,
                      "interrupted context not restored")
                resumed = True
        if pc in (sym["done"], sym["fault"]):
            m.emu_stop()

    cpu.hook_add(uc.UC_HOOK_CODE, step)
    cpu.emu_start(elf["e_entry"], 0, timeout=1_000_000, count=5000)
    check(cpu.reg_read(rv.UC_RISCV_REG_MTVEC) == sym["trap"], "missing direct vector")
    pc = cpu.reg_read(rv.UC_RISCV_REG_PC)
    if cause not in (None, TIMER):
        check(pc == sym["fault"] and not resumed, "unexpected trap did not fail closed")
        check(cpu.reg_read(rv.UC_RISCV_REG_T0) == cause
              and cpu.reg_read(rv.UC_RISCV_REG_T1) == sym["cycle_lo"], "wrong fault record")
        return
    check(pc == sym["done"] and index == len(reads), "wrong finish or poll count")
    check(cpu.reg_read(rv.UC_RISCV_REG_A0) == result, "wrong wait result")
    check(cpu.reg_read(rv.UC_RISCV_REG_SP) == sym["__stack_top"], "unbalanced stack")
    check(resumed == (cause == TIMER), "timer did not resume at interrupted PC")
    check(cpu.reg_read(rv.UC_RISCV_REG_MIE) == (MEIE if resumed else MEIE | MTIE),
          "wrong interrupt mask")


def exercise(elf):
    sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    # Guard the instructions whose host-dependent results we replace.
    code = elf.get_section_by_name(".text")
    for name, opcode in (("cycle_hi", 0xC8002573), ("cycle_lo", 0xC0002573)):
        offset = sym[name] - code["sh_addr"]
        check(code.data()[offset:offset + 4] == opcode.to_bytes(4, "little"), f"wrong CSR: {name}")

    trial(elf, sym, [100, 107, 108])
    trial(elf, sym, [WORD - 9, WORD - 2, WORD - 1])
    trial(elf, sym, [WORD - 3, WORD + 4, WORD + 5])
    trial(elf, sym, [(1 << 64) - 3, 4, 5])
    trial(elf, sym, [100] * 16, result=1)
    trial(elf, sym, [100] * 15 + [108])
    trial(elf, sym, [(i * WORD - 1, i * WORD) for i in range(1, 17)], result=1)
    trial(elf, sym, [WORD - 3, (WORD - 1, WORD), WORD + 4, WORD + 5])
    trial(elf, sym, [100, (107, WORD + 100), WORD + 100], cause=TIMER)
    trial(elf, sym, [100, 101], cause=7)           # store access fault, not an IRQ
    trial(elf, sym, [100, 101], cause=0x8000000B)  # unexpected external interrupt
    print("RV32 simulation: clock, bounded timeout, rollover, preemption and traps passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    args = parser.parse_args()
    (ROOT / ".local").mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT / ".local") as out:
        with build(args.blood_esp.resolve(), Path(out)).open("rb") as stream:
            exercise(ELFFile(stream))
