"""A second fixed relay; keep the 324-word passive witness intact."""
from pathlib import Path
from struct import pack
import sys
from zlib import crc32

from beacon_rv32 import SHA
from firstlight_rv32 import Image, Rejected, SRAM, check, rv, uc
from relay_rv32 import BASE, FENCE, HEADER, PC, R, SOURCE, SP, TOP, W, Witness
from startup import verify as startup
from supervised_cpu import core, early

STAGE = "7b6e129edcb715e447add58dbf782d2d57416d4ec0a9dee7859c40b00569f0fa"


class Pair:
    """The test, not the descriptor, fixes both identities and every copy boundary."""
    identities = (STAGE, SHA)
    span = 784
    crc = 0x956e9f5f

    def __init__(self, loader, app):
        self.stage, self.app = Image(loader), Image(app)
        check((self.stage.sha, self.app.sha) == self.identities, "wrong relay pair")
        for image, addr in ((self.stage, BASE), (self.app, SRAM)):
            check(image.entry == addr and image.stack_top == addr+65536, "wrong layout")
        self.text = self.stage.loads[0][3]
        self.payload = self.app.loads[0][3] + bytes(2)
        check(len(self.text) == 782 and len(self.payload) == self.span and
              crc32(self.payload) == self.crc, "unexpected stage or app")
        self.block = pack("<4s7I", b"BLS1", 32, SRAM, SRAM, self.span-2, self.span, self.crc, 0)
        self.block += self.payload
        self.count = self.span // 4
        offsets = range(0, self.span, 4)
        self.layout = [(R, HEADER+i) for i in range(0, 32, 4)] + [(R, SOURCE+self.span-4)]
        self.ops = self.layout + [(R, SOURCE+i) for i in offsets]
        self.copy = len(self.ops)
        self.ops += [op for i in offsets for op in ((R, SOURCE+i), (W, SRAM+i))]
        self.compare = len(self.ops)
        self.ops += [op for i in offsets for op in ((R, SRAM+i), (R, SOURCE+i))]
        self.final = len(self.ops)
        self.ops += self.layout


class Observer(Witness):
    """Reuse the passive boundary, stack and primitive hooks, not its payload size."""
    def memory(self, m, kind, addr, size, value, arg):
        if not self.activated or self.arrived or TOP-16384 <= addr < addr+size <= TOP:
            return super().memory(m, kind, addr, size, value, arg)
        ops = self.inputs.ops
        check(self.index < len(ops) and size == 4 and self.arm == (kind, addr) == ops[self.index],
              "wrong fixed relay word")
        if kind == W:
            check(value == self.words[SOURCE+(addr-SRAM)], "wrong copied word")
            self.words[addr] = value
            self.writes += 1
        else:
            check(m.mem_read(addr, 4) == pack("<I", self.words[addr]), "wrong sampled word")
        self.index += 1
        self.arm = None

    def transfer(self, m, pc, size, arg):
        pair = self.inputs
        check(self.entered and self.index == len(pair.ops) and self.arm is None and
              self.fault is None and not self.arrived, "transfer before verification")
        self.route.append(pc)
        check(self.route == [FENCE, FENCE+4, FENCE+8, SRAM][:len(self.route)], "wrong transfer")
        if pc == FENCE+4:
            check(self.writes == pair.count and m.mem_read(SRAM, pair.span) == pair.payload,
                  "late destination change")
            check(m.mem_read(HEADER, len(pair.block)) == pair.block, "late source change")
            m.mem_protect(SRAM, (pair.span+4095) & ~4095, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        if pc == SRAM:
            check(m.reg_read(rv.UC_RISCV_REG_RA) == FENCE+12 and m.reg_read(SP) == TOP-32,
                  "wrong payload entry")
            self.arrived = True
            if self.stop_on_call:
                m.emu_stop()


def run(pair, injection=None, *, fill=0xa5, pause=None):
    m = core(pair.stage)
    m.mem_map(HEADER, (len(pair.block)+4095) & ~4095, uc.UC_PROT_READ)
    m.mem_write(HEADER, pair.block)
    size = (pair.span+4095) & ~4095
    m.mem_map(SRAM, size, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
    m.mem_write(SRAM, bytes([fill])*size)
    m.mem_write(TOP-16384, bytes([fill])*16384)
    seen = Observer(m, pair, fault=injection, pause=pause, stop_on_call=True)
    m.emu_start(BASE, 0, count=200000+pair.count*640, timeout=5_000_000)
    check(not m.query(uc.UC_QUERY_TIMEOUT) and seen.fault is None and seen.arm is None and
          m.mem_read(SRAM+pair.span, size-pair.span) == bytes([fill])*(size-pair.span),
          "timeout, missed injection or overrun")
    if pause is not None:
        check(seen.paused and not seen.route, "wrong trap site")
        startup.fault(m, pair.stage, 5, m.reg_read(rv.UC_RISCV_REG_A0))
    elif injection is None:
        check(seen.arrived and m.reg_read(PC) == SRAM and seen.result is None, "no transfer")
    else:
        check(not seen.arrived and seen.result is not None and m.reg_read(PC) == BASE+40,
              "no firmware refusal")
    return seen


def verify(pair):
    early(pair.stage)
    for fill in (0xa5, 0x5a):
        seen = run(pair, fill=fill)
        print(f"{fill:#x}: {seen.index} ops, {seen.writes} writes, {TOP-seen.low} stack bytes")
    failures = [0]*5

    def refuse(at, addr, mask, code, index, writes):
        trial = run(pair, (at, addr, mask))
        check((trial.result, trial.index, trial.writes) == (code, index, writes), "wrong stop")
        failures[code-1] += 1

    for i, (_, addr) in enumerate(pair.layout):
        for bit in range(0 if i < 8 else 16, 32):
            refuse(0, addr, 1 << bit, 1, i+1, 0)
            refuse(pair.final, addr, 1 << bit, 5, pair.final+i+1, pair.count)
    for n in range(pair.count):
        mask = 1 << (n % (16 if n == pair.count-1 else 32))
        refuse(0, SOURCE+4*n, mask, 2, pair.copy, 0)
        refuse(pair.copy, SOURCE+4*n, mask, 4, pair.final, pair.count)
        for window in (SOURCE, SRAM):
            refuse(pair.compare, window+4*n, mask, 3, pair.compare+2*(n+1), pair.count)
    check(failures == [272, 196, 392, 196, 272], "fault coverage")
    for at in (0, pair.copy+1, pair.compare, pair.final):
        run(pair, pause=at)
    for addr, msg in ((SRAM, "late destination change"), (SOURCE, "late source change")):
        try:
            run(pair, (pair.final, addr, 1))
        except Rejected as exc:
            check(str(exc) == msg, "wrong observer stop")
        else:
            raise AssertionError("late change not detected by observer")
    print(f"{sum(failures)} firmware refusals {failures}; four traps, two observer cuts")


if __name__ == "__main__":
    verify(Pair(*map(Path, sys.argv[1:])))
