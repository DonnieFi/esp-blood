"""Read-only instruction witness for the pinned original ROM and unchanged RAM beacon."""
from pathlib import Path
import sys
from typing import NamedTuple

from beacon_rv32 import CONF, PACKETS, TX, line
from firstlight_rv32 import Rejected, SRAM, check, rv, uc
from ram_beacon import Report
from ram_copy import CALL
from ram_peer import Peer, Plan
from ram_select import ROUTE
from rom_main import PLIC

TRAP = SRAM + 0x300
START = (*range(0, 0x28, 4), 0x34)
REGS = (rv.UC_RISCV_REG_MSTATUS, rv.UC_RISCV_REG_MIE, rv.UC_RISCV_REG_MIP,
        rv.UC_RISCV_REG_MTVEC, rv.UC_RISCV_REG_SP)
A0, A1 = rv.UC_RISCV_REG_A0, rv.UC_RISCV_REG_A1


class State(NamedTuple):
    offset: int
    status: int
    enable: int
    pending: int
    vector: int
    stack: int
    controller: int
    route: int | None
    priority: int | None


class Record(NamedTuple):
    calls: tuple
    start: tuple
    vector: tuple
    enables: tuple
    ops: tuple
    result: int
    counts: tuple


def observe(rom, plan, fill, slc, flag):
    boot = Report(rom, Peer(plan, flag=flag), fill, slc=slc)
    calls, start, vector, ops = [], [], [], []
    counts = [0, 0]
    read = None

    def before(m, pc, n, _):
        nonlocal read
        counts[int(pc >= SRAM)] += 1
        if pc == CALL:
            calls.append((pc, n, m.reg_read(rv.UC_RISCV_REG_A5)))
        if pc < SRAM:
            return
        off = pc-SRAM
        if len(start) < len(START) or off in START:
            start.append(State(off, *(m.reg_read(reg) for reg in REGS),
                               boot.words[PLIC], boot.words.get(ROUTE), boot.words.get(PLIC+20)))
        if off == 0x1c:  # Before BNE, after readback
            vector.append((m.reg_read(A0), m.reg_read(A1)))
        if read is not None:
            check(off == 0x2e, "missing load result")
            ops.append(("r", read, m.reg_read(A0)))
            read = None
        elif off == 0x2c:
            read = m.reg_read(A0)
        elif off == 0x30:
            ops.append(("w", m.reg_read(A0), m.reg_read(A1)))

    boot.m.hook_add(uc.UC_HOOK_CODE, before)
    boot.run()
    check(read is None and len(ops) == boot.app.index, "incomplete MMIO witness")
    writes = tuple(v for op, addr, v, _ in boot.bus if op == b"w" and addr == PLIC)
    return Record(tuple(calls), tuple(start), tuple(vector), writes, tuple(ops),
                  boot.app.result, tuple(counts))


def verify(r, slc, flag):
    check(r.calls == ((CALL, 2, SRAM),), "original call")
    check(tuple(s.offset for s in r.start) == START, "startup order")
    mask, route = (2, 1) if slc else (0, None)
    for s in r.start:
        off = s.offset
        check(s.status == (8 if off == 0 else 0) and s.enable == (mask if off < 8 else 0)
              and s.pending == 0, "CPU interrupt registers")
        check(s.vector == (0x40001501 if off < 0x18 else TRAP)
              and s.stack == (0x4087e5f0 if off < 0x24 else 0x40810000), "vector or SP")
        check(s.controller == mask and s.route == s.priority == route, "controller or route")
    check(r.vector == ((TRAP, TRAP),), "trap vector comparison")
    check(r.enables == ((0, 0, 2, 0x22, 2, 0x22, 2) if slc else (0, 0, 0x20, 0, 0x20, 0)),
          "ROM controller writes")
    if slc:
        check(r.ops == (("r", PLIC, 2),) and r.result == 70, "expected quiet refusal")
        check(r.counts == (104684, 51), "refusal path length")
    else:
        stores = [(addr, v) for op, addr, v in r.ops if op == "w"]
        check(r.ops == tuple(line(1 + 32*flag)) and len(r.ops) == 42 and r.result == 74+flag
              and stores == [(TX, b) for b in PACKETS[flag]] + [(CONF, 1)], "contrast I/O")
        check(r.counts == (103705, 604), "contrast path length")


def damaged(r):
    # Corrupt the captured evidence only. Never mutate the emulated CPU.
    yield r._replace(calls=())
    yield r._replace(start=r.start[:2]+r.start[3:])
    yield r._replace(vector=((TRAP, TRAP+4),))
    yield r._replace(enables=r.enables[:-1])
    yield r._replace(ops=(("r", PLIC, 4),)+r.ops[1:])
    yield r._replace(ops=r.ops+(("w", CONF, 1),))
    yield r._replace(result=r.result ^ 1)
    yield r._replace(counts=r.counts[::-1])
    for i, s in enumerate(r.start):
        for k, v in enumerate(s):
            bad = State(*s[:k], 0 if v is None else v ^ 1, *s[k+1:])
            yield r._replace(start=r.start[:i]+(bad,)+r.start[i+1:])


def exercise(rom, plan):
    rejected = 0
    for slc in (True, False):
        for flag in (0, 1):
            for fill in (0xa5, 0x5a):
                r = observe(rom, plan, fill, slc, flag)
                verify(r, slc, flag)
                for bad in damaged(r):
                    try:
                        verify(bad, slc, flag)
                    except Rejected:
                        rejected += 1
                    else:
                        raise AssertionError("accepted corrupted startup evidence")
    check(rejected == 856, "negative control count")
    print("8 ROM-to-app instruction witnesses; 856 rejected host record changes. No hardware.")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), Plan(Path(sys.argv[2])))
