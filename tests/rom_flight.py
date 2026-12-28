"""ROM reset, Flight and the complete two-stack program share a single CPU."""
import gc
import sys
from collections import deque
from pathlib import Path
from struct import unpack_from

from c6_rom import BASE as RESET
from duet_contract import A0, END, LOW, PC, SP, check, rv, uc
from duet_faults import Fault
from duet_wire import Observer
from firstlight_rv32 import END as SRAM_END
from flight_capsule import END as PAYLOAD_END
from flight_capsule import SPLIT, TAIL, seal
from flight_contract import APP, BASE, HEADER, RO, TOP, WORDS, Inputs
from flight_rv32 import FIRST, LAST, OPS, ORIGIN, TARGETS, VERIFY, Witness
from rom_duet import Boot
from rom_flash import Flash
from rom_load import CALL
from rom_main import FLASH, RTC, TG0, TG1, UART, USB, Main
from rom_reset import SP0
from rom_wake import flash_reads

TRACE = (29303, "1c348d3e1e281392e22347ba0f05a626f56af2dfc975ed3311d55828bf05d0ab",
         "a29540b8cca65e65a1a9ec72c2fa7e140591c9680ae8d78e1a0f4ed7d477e6f7")


class Flight(Boot):
    def __init__(self, rom, pair, fill, edits=()):
        Main.__init__(self, rom, poison=fill)
        self.delivered = self.entered = self.stage = False
        self.lab = Observer(pair.app)
        data, self.segments = seal(pair)
        self.low = SP0
        self.operations = deque((op, addr+i, offset+i, unpack_from("<I", buf, i)[0])
                                for addr, offset, buf in self.segments
                                for op in (b"w", b"r") for i in range(0, len(buf), 4))
        m = self.m
        self.flash = Flash(m, data, self.words, None)
        m.hook_add(uc.UC_HOOK_CODE, self.selected_flash, None, FLASH, FLASH)
        m.hook_add(uc.UC_HOOK_CODE, self.transfer, None, CALL, CALL)
        m.hook_add(uc.UC_HOOK_BLOCK, self.sram, None, APP, SRAM_END-1)
        for lo, hi in ((1, APP-1), (SRAM_END, 0xffffffff)):
            m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.external, None, lo, hi)
        self.witness = Witness(m, pair, edits=edits, stop=False)
        self.lab.attach(m)

    def transfer(self, m, pc, size, _):
        f = self.flash
        check(not self.before_loader and not self.delivered and size == 2
              and m.reg_read(rv.UC_RISCV_REG_A5) == BASE, "unexpected ROM call")
        check(not self.operations and self.low == 0x4087e310
              and f.reads == flash_reads(SPLIT, PAYLOAD_END, TAIL), "ROM copy or flash reads")
        seen = (f.count, f.trace.hexdigest(), f.complete())
        check(seen == TRACE and self.delays == [0x400175F0, 0x40017600], f"ROM trace {seen}")
        banner = b"SPIWP:0xee\r\nmode:DIO, clock div:2\r\n"
        for addr, _, data in self.segments:
            check(m.mem_read(addr, len(data)) == data, "ROM output bytes")
            banner += f"load:{addr:#x},len:{len(data):#x}\r\n".encode()
        for port in (UART, USB):
            out = bytes(v for op, a, v, _ in f.bus if op == b"w" and a == port)
            check(out == banner + b"entry 0x40860000\r\n", "unexpected console log")
        check(self.words[RTC] == 0x13214 and self.words[RTC+4] == 200000
              and self.words[TG0] == self.words[TG1] == 0x4c000, "watchdog sample drift")
        self.snapshot = self.words.copy()
        # Only page permissions change. Flight must populate both destinations.
        m.mem_protect(APP, SRAM_END-APP, uc.UC_PROT_NONE)
        m.mem_protect(BASE, 4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_protect(HEADER, 0x7000, uc.UC_PROT_READ)
        for addr, length in ((TOP-16384, 16384), (APP, 0x7000), (RO, 4096), (LOW, END-LOW)):
            m.mem_protect(addr, length, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        self.delivered = True

    def sram(self, m, pc, size, _):
        check(self.delivered, "premature SRAM entry")
        if not self.stage:
            check(pc == BASE and m.reg_read(rv.UC_RISCV_REG_RA) == CALL+2
                  and m.reg_read(SP) == 0x4087e450 and m.reg_read(rv.UC_RISCV_REG_GP) == 0
                  and m.reg_read(rv.UC_RISCV_REG_MSTATUS) == 8 and m.reg_read(rv.UC_RISCV_REG_MIE) == 0
                  and m.reg_read(rv.UC_RISCV_REG_MTVEC) == 0x40001501, "bad ROM handoff")
            self.stage = True
        if BASE <= pc < pc+size <= BASE+782:
            check(not self.entered, "returned to Flight")
        else:
            check(APP <= pc < pc+size <= APP+len(self.lab.image.text), "unknown SRAM execution")
            if not self.entered:
                check(pc == APP and m.reg_read(rv.UC_RISCV_REG_MTVEC) == BASE+768
                      and not m.reg_read(rv.UC_RISCV_REG_MSTATUS) & 8 and not m.reg_read(rv.UC_RISCV_REG_MIE),
                      "invalid Duet handoff")
                self.entered = True

    def memory(self, *args):
        if self.delivered and not self.entered:
            self.witness.memory(*args)
        else:
            if self.delivered:
                check(self.witness.arrived, "early Duet access")
            super().memory(*args)

    def observe(self, fault=None, result=0):
        depth = super().observe(fault, result)
        self.witness.finish(self.m, None, len(OPS), WORDS)
        return depth

    def refuse(self, result, cursor, stores):
        m = self.m
        m.emu_start(RESET, 0, timeout=20_000_000, count=10_000_000)
        self.witness.finish(m, result, cursor, stores)
        check(m.reg_read(PC) == BASE+40 and m.reg_read(A0) == result and self.stage
              and not self.entered and not self.lab.events and not self.lab.live
              and self.snapshot == self.words, "wrong Flight refusal or early Duet access")


def controls(rom, pair, fill):
    # Damage after ROM readback. Check the exact stopping operand, not just park.
    cases = [
        ([(0, HEADER, 1)], 1, 1, 0),
        ([(12, ORIGIN[-1], 1 << 24)], 1, 13, 0),
        ([(13, ORIGIN[0], 1)], 2, FIRST, 0),
        ([(LAST, HEADER+44, 1)], 5, LAST+12, WORDS),
        ([(LAST+12, ORIGIN[-1], 1 << 16)], 5, LAST+13, WORDS),
    ]
    for k in (0, 6276, 6277, 6280):
        copy, compare = FIRST+2*k, VERIFY+2*k
        cases.extend([
            ([(copy, ORIGIN[k], 1)], 4, LAST, WORDS),
            ([(copy+1, ORIGIN[k], 1)], 3, compare+2, WORDS),
            ([(compare, TARGETS[k], 1)], 3, compare+2, WORDS),
        ])
    check(len(cases) == 17 and {r for _, r, _, _ in cases} == set(range(1, 6)), "missing loader cases")
    for edits, result, cursor, stores in cases:
        Flight(rom, pair, fill, edits).refuse(result, cursor, stores)
        gc.collect()  # Release the CPU and its callback cycles between trials.
    for k in (0, 6280):
        boot = Flight(rom, pair, fill, [(LAST, TARGETS[k], 1)])
        try:
            boot.observe()
        except AssertionError as exc:
            check(str(exc) == "bytes changed after verification" and not boot.entered
                  and boot.witness.index == len(OPS) and not boot.witness.pending
                  and not boot.lab.events, "unexpected late stop")
        else:
            raise AssertionError("missed late change")
    print(fill, "17 Flight refusals; two observer-only late changes", flush=True)


def exercise(rom, pair):
    faults = ((1, "length", 343, 7), (2, "held", 3, 10), (3, "held", 4, 10),
              (5, "arp", 335, 7), (7, "bit", 367, 7))
    stopped = set()
    for fill in (0x5a, 0xa5):
        direct, staged = Boot(rom, pair.app, fill), Flight(rom, pair, fill)
        check(direct.observe() == staged.observe() == 145652, "stack span")
        a, b = direct.lab, staged.lab
        check(a.events == b.events and len(b.events) == 3147
              and a.objects == b.objects and a.polls == b.polls, "Duet differs from direct path")
        check(len(staged.flash.reads) == 6515 and sum(len(s[2])//4 for s in staged.segments) == 6489,
              "ROM load totals")
        print(fill, "ROM 6489 words, Flight 6281 words; direct and staged match:"
              " eight polls, 3147 slot operations, seven frames", flush=True)
        del direct, staged, a, b
        gc.collect()
        controls(rom, pair, fill)
        for turn, field, seed, result in faults:
            Flight(rom, pair, fill).observe(Fault(turn, field, seed), result)
            stopped.add((fill, turn))
            gc.collect()
    check(len(stopped) == 10, "missing Duet faults")
    print("10 Duet faults stopped on the affected turn")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), Inputs(Path(sys.argv[2]), Path(sys.argv[3])))
