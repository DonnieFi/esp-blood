"""Observe the actual two-section transfer. No flash, board, network or host jump."""
from struct import pack, unpack_from

from duet_contract import A0, PC, SP, check, rv, uc
from firstlight_rv32 import END
from flight_contract import APP, BASE, HEADER, RO, SOURCE, TEXT, TOP, WORDS
from startup import verify as startup
from supervised_cpu import core

R, W = uc.UC_MEM_READ, uc.UC_MEM_WRITE
FENCE = BASE+0x13a
ROUTE = (FENCE, FENCE+4, FENCE+8, APP)
# List both destination intervals independently, never from descriptor fields.
TARGETS = (*range(APP, 0x40806214, 4), *range(RO, 0x4080c010, 4))
ORIGIN = range(SOURCE, 0x40867254, 4)
FIELDS = (*range(HEADER, SOURCE, 4), ORIGIN[-1])
PAIRS = tuple(zip(ORIGIN, TARGETS, strict=True))
LAYOUT = tuple((R, a) for a in FIELDS)
SCAN = tuple((R, a) for a in ORIGIN)
COPY = tuple(pair for src, dst in PAIRS for pair in ((R, src), (W, dst)))
COMPARE = tuple(pair for src, dst in PAIRS for pair in ((R, dst), (R, src)))
OPS = LAYOUT + SCAN + COPY + COMPARE + LAYOUT
FIRST = len(LAYOUT)+len(SCAN)
VERIFY = FIRST+len(COPY)
LAST = VERIFY+len(COMPARE)
GAPS = ((APP+TEXT, RO), (RO+16, 0x40811000), (0x40852000, BASE))


def snapshot(m):
    return tuple(bytes(m.mem_read(a, b-a)) for a, b in GAPS)


class Witness:
    def __init__(self, m, inputs, *, edits=(), pause=None, stop=True):
        check(len(TARGETS) == WORDS and len(OPS) == 31431, "bad independent schedule")
        self.inputs, self.pause, self.stop = inputs, pause, stop
        self.pending = list(edits)
        self.words = {HEADER+i: unpack_from("<I", inputs.block, i)[0]
                      for i in range(0, len(inputs.block), 4)}
        self.start = self.live = self.arrived = self.paused = False
        self.index = self.stores = self.loads = 0
        self.value = self.sample = self.result = self.armed = None
        self.bottom, self.written, self.route = TOP, set(), []
        self.gaps = None
        for pc in (BASE, BASE+40, BASE+44, BASE+46, BASE+48, BASE+52, FENCE+12, *ROUTE):
            m.hook_add(uc.UC_HOOK_CODE, self.code, None, pc, pc)

    def code(self, m, pc, size, _):
        check(not self.arrived and self.armed is None, "unexpected Flight re-entry")
        if pc == BASE+46:  # raw lw has retired, before the helper returns
            check(self.value is not None and m.reg_read(A0) == self.value, "wrong loaded value")
            self.value = None
            return
        check(self.value is None, "missing load result")
        if pc == BASE:
            check(not self.start and m.mem_read(BASE, len(self.inputs.text)) == self.inputs.text
                  and m.mem_read(HEADER, len(self.inputs.block)) == self.inputs.block, "missing initial bytes")
            self.gaps = snapshot(m)
            self.start = True
        elif pc == BASE+52:
            check(self.start and not self.live and m.reg_read(SP) == TOP
                  and m.reg_read(rv.UC_RISCV_REG_MTVEC) == BASE+0x300
                  and m.reg_read(rv.UC_RISCV_REG_MIE) == 0
                  and not m.reg_read(rv.UC_RISCV_REG_MSTATUS) & 8, "bad Flight startup")
            self.live = True
        elif pc == BASE+40:
            check(self.live and not self.route and m.reg_read(SP) == TOP, "wrong refusal route")
            self.result = m.reg_read(A0)
            m.emu_stop()
        elif pc in (BASE+44, BASE+48):
            check(self.live and not self.route and self.index < len(OPS), "extra operation")
            if self.index == self.pause:
                self.paused = True
                m.emu_stop()
                return
            while self.pending and self.pending[0][0] == self.index:
                _, addr, mask = self.pending.pop(0)
                check(addr in self.words and 0 < mask < 1 << 32, "invalid disturbance")
                self.words[addr] ^= mask
                m.mem_write(addr, pack("<I", self.words[addr]))  # synthetic error, not a guest store
            if pc == BASE+48:
                check(m.reg_read(rv.UC_RISCV_REG_A1) == self.sample, "wrong store argument")
            self.armed = (R if pc == BASE+44 else W, m.reg_read(A0))
        else:
            self.transfer(m, pc)

    def memory(self, m, kind, addr, size, value, _):
        check(self.live and not self.arrived and not self.route and self.value is None,
              "outside Flight data window")
        if TOP-16384 <= addr < addr+size <= TOP:
            check(self.armed is None and TOP-16384 <= m.reg_read(SP) <= addr, "stack bounds")
            self.bottom = min(self.bottom, addr)
            if kind == W:
                self.written.update(range(addr, addr+size))
            else:
                check(kind == R and self.written.issuperset(range(addr, addr+size)), "uninitialized stack")
            return
        check(size == 4 and (kind, addr) == self.armed == OPS[self.index], "wrong transfer operand")
        if kind == W:
            check(addr not in self.words and value == self.sample, "wrong or duplicate store")
            self.sample = None
            self.words[addr] = value
            self.stores += 1
        else:
            self.value = self.words[addr]
            if FIRST <= self.index < VERIFY:
                # Latch the checked load, not a second source sample at store time.
                check(self.sample is None and addr == ORIGIN[self.stores], "unpaired copy")
                self.sample = self.value
            self.loads += 1
        self.index += 1
        self.armed = None

    def transfer(self, m, pc):
        check(self.live and not self.pending and self.index == len(OPS)
              and self.loads == 25150 and self.stores == WORDS, "incomplete Flight verification")
        self.route.append(pc)
        check(tuple(self.route) == ROUTE[:len(self.route)], "wrong transfer route")
        if pc == FENCE+4:
            check(m.mem_read(APP, TEXT) + m.mem_read(RO, 16) == self.inputs.payload
                  and m.mem_read(HEADER, len(self.inputs.block)) == self.inputs.block
                  and snapshot(m) == self.gaps, "bytes changed after verification")
            # Observer protections only. No instruction or register supplied by the host.
            m.mem_protect(APP, 0x7000, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
            m.mem_protect(RO, 4096, uc.UC_PROT_READ)
        if pc == APP:
            check(m.reg_read(rv.UC_RISCV_REG_RA) == FENCE+12 and m.reg_read(SP) == TOP-32,
                  "unexpected application entry")
            self.arrived = True
            if self.stop:
                m.emu_stop()

    def finish(self, m, result, count, stores):
        check(self.live and not self.pending and self.armed is None and self.value is self.sample is None
              and not m.query(uc.UC_QUERY_TIMEOUT), "timeout or incomplete observation")
        check(self.result == result and self.index == count and self.stores == stores
              and self.index == self.stores+self.loads and snapshot(m) == self.gaps,
              "wrong stop, cursor, store count or gap")
        check(self.arrived == (result is None) and tuple(self.route) == (ROUTE if self.arrived else ()),
              "missing or unexpected transfer")


def execute(inputs, *, edits=(), fill=0xa5, pause=None):
    m = core(inputs.stage)
    m.mem_map(APP, BASE-APP, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
    m.mem_write(APP, bytes([fill])*(BASE-APP))
    m.mem_map(HEADER, TOP-16384-HEADER, uc.UC_PROT_READ)
    m.mem_write(HEADER, inputs.block)
    m.mem_write(TOP-16384, bytes([fill])*16384)
    seen = Witness(m, inputs, edits=edits, pause=pause)
    m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, seen.memory, None, APP, END-1)
    m.emu_start(BASE, 0, count=7_000_000, timeout=10_000_000)
    check(not m.query(uc.UC_QUERY_TIMEOUT) and seen.live and seen.armed is seen.value is None
          and not seen.pending and snapshot(m) == seen.gaps, "timeout or incomplete run")
    if pause is not None:
        check(seen.paused and seen.index == pause and not seen.arrived and not seen.route, "wrong pause")
        startup.fault(m, inputs.stage, 5, m.reg_read(A0))
    elif seen.result is None:
        check(m.reg_read(PC) == APP, "not at application entry")
        seen.finish(m, None, len(OPS), WORDS)
    else:
        check(not seen.arrived and m.reg_read(PC) == BASE+40 and not seen.route
              and seen.sample is None, "not at Flight park")
    return seen


def exercise(inputs):
    from collections import Counter
    from zlib import crc32

    cases, traps, late = Counter(), set(), set()
    edges = (0, TEXT//4-1, TEXT//4, WORDS-1)
    for fill in (0x5a, 0xa5):
        good = execute(inputs, fill=fill)
        print("fill", fill, "ordered operands", good.index, "loads", good.loads,
              "stores", good.stores, "stack operand span", TOP-good.bottom,
              "route", [hex(pc) for pc in good.route], flush=True)

        def refuse(index, addr, mask, result, stop, *extra, fill=fill):
            edits = [(index, addr, mask), *extra]
            seen = execute(inputs, edits=edits, fill=fill)
            check((seen.result, seen.index, seen.stores, seen.loads) ==
                  (result, stop, 0 if result <= 2 else WORDS, stop-(0 if result <= 2 else WORDS)),
                  f"wrong refusal at {index}, {addr:#x}")
            cases[result] += 1

        for i, addr in enumerate(FIELDS[:-1]):
            mask = 1 << ((i+fill) % 32)
            refuse(i, addr, mask, 1, i+1)
            refuse(LAST+i, addr, mask, 5, LAST+i+1)
        for mask in (1 << 16, 1 << 24):
            refuse(12, ORIGIN[-1], mask, 1, 13)
            refuse(LAST+12, ORIGIN[-1], mask, 5, LAST+13)
            changed = bytearray(inputs.payload)
            changed[-(2 if mask == 1 << 16 else 1)] ^= 1
            # A producer changing the declared CRC cannot redefine the pinned check.
            refuse(0, ORIGIN[-1], mask, 1, 10,
                   (0, HEADER+36, crc32(changed) ^ crc32(inputs.payload)))

        for k in edges:
            src, dst = PAIRS[k]
            read, compare = FIRST+2*k, VERIFY+2*k
            bit = 1 << ((k+fill) % 16)
            refuse(len(LAYOUT)+k, src, bit, 2, FIRST)
            refuse(read, src, bit, 4, LAST)
            refuse(read+1, src, bit, 3, compare+2)
            refuse(compare, dst, bit, 3, compare+2)
            refuse(compare+1, src, bit, 3, compare+2)
            refuse(compare, src, bit, 4, LAST, (compare, dst, bit))

            # The comparison has already consumed this word. Only the external
            # observer sees the late change. Never execute the damaged payload.
            try:
                execute(inputs, edits=[(LAST, dst, bit)], fill=fill)
            except AssertionError as exc:
                check(str(exc) == "bytes changed after verification", "wrong late-change stop")
                late.add((fill, k))
            else:
                raise AssertionError("observer missed changed destination")

        for cursor in (0, FIRST, FIRST+2*(TEXT//4)+1, VERIFY, LAST):
            seen = execute(inputs, fill=fill, pause=cursor)
            check(seen.stores == (0 if cursor <= FIRST else TEXT//4 if cursor < VERIFY else WORDS),
                  "wrong trap prefix")
            traps.add((fill, cursor))

    check(cases == {1: 32, 2: 8, 3: 24, 4: 16, 5: 28}
          and len(traps) == 10 and len(late) == 8, "incomplete case set")
    print(cases.total(), "firmware refusals by result", sorted(cases.items()))
    print(len(traps), "explicit trap entries;", len(late), "observer-only late stops (not firmware)")


if __name__ == "__main__":
    import sys
    from pathlib import Path

    from flight_contract import Inputs

    exercise(Inputs(Path(sys.argv[1]), Path(sys.argv[2])))
