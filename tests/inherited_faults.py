"""Faults and observation limits for the passive diagnostic. No device access."""
import argparse
from pathlib import Path

from direct_arrival import Stack
from direct_inherited import RTC, SELECT, SHA, TG, changed, reads
from firstlight_rv32 import Image, Rejected, SRAM, check, rv, uc
from rom_inherited import GATES, Survey, slot
from rom_load import CALL
from rom_reset import PC
from supervised_cpu import Trace


def pending_site(image):
    # Unicorn ignores writes to the machine external/timer/software pending
    # bits. Locate the single real CSR read and model its output only.
    text, = (b for _, _, _, b in image.loads if b)
    offset, = (i for i in range(0, len(text)-3, 2)
               if int.from_bytes(text[i:i+4], "little") & 0xfffff07f == 0x34402073)
    reg = (int.from_bytes(text[offset:offset+4], "little") >> 7) & 31
    check(reg != 0, "unused pending result")
    return image.code[0][0]+offset+4, rv.UC_RISCV_REG_X0+reg


def passive_controls(image):
    quiet, = (a for name, a in image.sym.items() if ".quiet$" in name)
    trap = image.sym["trap"]
    following, dest = pending_site(image)
    changes = [(quiet, rv.UC_RISCV_REG_MSTATUS, 8), (quiet, rv.UC_RISCV_REG_MIP, 2)]
    changes += [(quiet, rv.UC_RISCV_REG_MIE, n) for n in (8, 128, 2048)]
    changes += [(quiet, rv.UC_RISCV_REG_MTVEC, n) for n in (trap | 1, trap+256)]
    changes += [(following, dest, n) for n in (8, 128, 2048)]
    count = 0

    def expect(ops, code, injection=None):
        nonlocal count
        trace = Trace(image, ops)
        Stack(trace.m, image.stack_top)
        seen = 0
        if injection:
            pc, reg, value, sweep = injection

            def inject(m, *_):
                nonlocal seen
                seen += 1
                if seen == sweep:
                    if reg == dest:
                        check(m.reg_read(reg) == 0, "preexisting pending input")
                    m.reg_write(reg, value)
                    check(m.reg_read(reg) == value, "fault did not stick")

            if reg == dest:
                previous = None

                def observe(m, at, size, arg):
                    nonlocal previous
                    if at == pc:
                        check(previous == (pc-4, 4), "pending CSR read not executed")
                        inject(m)
                    previous = at, size

                trace.m.hook_add(uc.UC_HOOK_CODE, observe)
            else:
                trace.m.hook_add(uc.UC_HOOK_CODE, inject, None, pc, pc)
        trace.run(code)
        check(not trace.m.query(uc.UC_QUERY_TIMEOUT) and trace.primitive is None
              and (not injection or seen == sweep), "incomplete injection or timeout")
        count += 1

    for second in (False, True):
        for fault in changes:
            expect(reads() if second else [], 52 if second else 40, (*fault, 1+second))
        for gate in GATES:
            expect(*changed(slot(gate), 0, second))
        for bit in set(range(32)) - {16, 17}:
            ops = reads()*2
            ops[slot(SELECT) + len(reads())*second] = ("r", SELECT, 1 << bit)
            expect(ops, 60)
    check(count == 84, "fault coverage")
    print("20 CPU controls, four zero gate responses and 60 unrelated selector changes.")


# Instruction observations from the first reset instruction to the first
# visit to park; NOT cycles, an upper bound or any model of a physical oscillator.
FINISH = 70679
CUTS = [(54643, 0x4001B0BA, 0), (69688, CALL, 0), (69689, SRAM, 0),
        (69730, SRAM+0x2C, 0), (70216, SRAM+0x2C, 48), (70649, SRAM+0x2C, 95),
        (FINISH-1, SRAM+0x72, 96)]


def challenge(boot):
    """Synthetic observer events after park, not CPU faults or physical writes."""
    m, stack = boot.m, boot.stack
    events = [
        ("write after handoff", boot.write, (m, 0, 4, 0, TG[0])),
        ("unexpected return to ROM", boot.rom_block, (m, CALL, 2, None)),
        ("unexpected app ROM data access", boot.rom_read, (m, uc.UC_MEM_READ, CALL, 2, 0, None)),
        ("non-stack data", stack.access, (m, uc.UC_MEM_READ, stack.top, 4, 0, None)),
        ("uninitialized stack read", stack.access, (m, uc.UC_MEM_READ, stack.top-512, 4, 0, None)),
    ]
    for message, fn, args in events:
        try:
            fn(*args)
        except Rejected as exc:
            check(str(exc) == message, "wrong rejection")
        else:
            raise AssertionError("missed " + message)


def countdown(rom, elf, fill):
    def exercise(limit, hidden):
        boot = Survey(rom, elf, fill, opened=2)
        # Additional variables outside the report. Deliberately not modeled
        # as resets or as live counters. Not even their values are sampled.
        unseen = {RTC+8: 80000, RTC+12: 4095, RTC+16: 4095}
        for group in TG:
            unseen.update({group+0x4C: 1 << 16, group+0x50: 26000000})
        check(not (boot.words.keys() & unseen.keys()), "would replace inherited words")
        boot.words.update({a: v if hidden else 0 for a, v in unseen.items()})
        events = []

        def issue(m, pc, size, arg):
            if len(events) == limit:
                m.emu_stop()
            else:
                events.append((pc, boot.app.index))

        boot.m.hook_add(uc.UC_HOOK_CODE, issue)
        if limit >= FINISH:
            check(boot.observe() == 60 and len(events) == FINISH, "missing complete survey")
            challenge(boot)
        else:
            boot.run(1_000_000)
            check(boot.app.result is None and len(events) == limit, "unexpected report")
        return events, (boot.m.reg_read(PC), boot.app.index)

    full, end = exercise(FINISH+100000, True)
    for spare, hidden in ((1, True), (1, False), (100000, False)):
        check(exercise(FINISH+spare, hidden) == (full, end), "observable difference")
    for limit, pc, completed in CUTS:
        issued, stop = exercise(limit, True)
        check(issued == full[:limit] and stop == full[limit] == (pc, completed), "prefix divergence")
    print(f"fill {fill:#x}: {FINISH} observed instructions to park, two margins × two unseen states, "
          f"{len(CUTS)} strict prefixes. Not elapsed time.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rom", type=Path)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    image = Image(args.elf)
    check(image.sha == SHA, "wrong passive ELF")
    passive_controls(image)
    for pattern in (0xA5, 0x5A):
        countdown(args.rom, args.elf, pattern)
