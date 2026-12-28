"""Observed original ROM -> standalone frame lab in synthetic RAM. No physical I/O."""
from collections import deque
from pathlib import Path
from struct import pack, unpack_from
import sys

from air_rv32 import ARGS, BASE, END as PAGE, RELEASED, RO, TOP, USABLE, ready, word
from airnet_rv32 import ASK, ANSWER, BOUND, Run, Slot, answer, lease, request
from c6_rom import BASE as RESET
from firstlight_rv32 import END, check, rv, uc
from lease_contract import LeaseImage
from network_dhcp import DISCOVER
from rom_flash import Flash
from rom_load import CALL
from rom_main import FLASH, RA, RTC, TG0, TG1, UART, USB, Main
from rom_relay import Chain
from rom_reset import PC, SP, SP0
from station_peers import frame
from wake_capsule import LEASE, seal


def flash_reads(split, end, tail):
    def words(lo, hi, pc=0x40030D18):
        return [(i, 4, pc) for i in range(lo, hi, 4)]

    return (words(0, 24)+words(0, 32)+words(32, split, 0x4001B0BA)
            + words(split, split+8)+words(split+8, end, 0x4001B0BA)
            + [(tail-1, 1, 0x4001AE6C)]+words(end, tail)+words(tail, tail+32, 0x40030C38))


class Cold(Chain):
    """Reuse the ROM access checks; Run observes the program's actual ABI entries."""
    def __init__(self, rom, run, fixture, fill, page=None):
        Main.__init__(self, rom, poison=fill)
        self.lab, self.fixture = run, fixture
        image = run.image
        raw, self.segments = seal(image, fixture)
        self.operations = deque((op, addr+i, offset+i, unpack_from("<I", data, i)[0])
                                for addr, offset, data in self.segments
                                for op in (b"w", b"r") for i in range(0, len(data), 4))
        self.low = SP0
        self.delivered = self.entered = self.live = False
        m = self.m
        self.flash = Flash(m, raw, self.words, None)
        m.hook_add(uc.UC_HOOK_CODE, self.selected_flash, None, FLASH, FLASH)
        m.hook_add(uc.UC_HOOK_CODE, self.transfer, None, CALL, CALL)
        m.hook_add(uc.UC_HOOK_BLOCK, self.sram, None, BASE, END-1)
        # A retained or seeded SRAM page, *before* reset. Only the producer may replace it later.
        self.initial = (pack("<II", run.mode, len(run.turns)) + bytes([fill])*4088
                        if page is None else page)
        check(len(self.initial) == 4096, "bad page size")
        self.expected[PAGE-BASE:PAGE-BASE+4096] = self.initial
        m.mem_write(PAGE, self.initial)
        start = image.sym["esp_app_main"]
        m.hook_add(uc.UC_HOOK_CODE, self.start, None, start, start)
        for pc, name in {**image.ports, image.poll: "poll"}.items():
            m.hook_add(uc.UC_HOOK_CODE, run.entry, name, pc, pc)
        m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, run.mailbox, None, PAGE, PAGE+4095)

    def transfer(self, m, pc, size, _):
        f, expected = self.flash, self.fixture
        check(not self.before_loader and not self.delivered and size == 2
              and m.reg_read(rv.UC_RISCV_REG_A5) == BASE, "wrong ROM call")
        split = self.segments[1][1]-8
        check(not self.operations and self.low == 0x4087e310
              and f.reads == flash_reads(split, split+8+len(self.lab.image.ro), len(f.raw)-32),
              "unfinished ROM copy")
        check((f.count, f.trace.hexdigest()) == (expected.count, expected.order)
              and f.complete() == expected.bus and self.delays == [0x400175F0, 0x40017600],
              "unexpected flash trace")
        log = b"SPIWP:0xee\r\nmode:DIO, clock div:2\r\n"
        for addr, _, data in self.segments:
            check(m.mem_read(addr, len(data)) == data, "bad ROM bytes")
            log += f"load:{addr:#x},len:{len(data):#x}\r\n".encode()
        for port in (UART, USB):
            out = bytes(v for op, a, v, _ in f.bus if op == b"w" and a == port)
            check(out == log+b"entry 0x40800000\r\n", "ROM output")
        check(self.words[RTC] == 0x13214 and self.words[RTC+4] == 200000
              and self.words[TG0] == self.words[TG1] == 0x4c000, "watchdog word drift")
        self.snapshot = self.words.copy()
        # Observer-side page guards, not hardware permissions or firmware checks.
        m.mem_protect(BASE, END-BASE, uc.UC_PROT_NONE)
        m.mem_protect(BASE, (expected.text_size+4095) & ~4095, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_protect(RO, 4096, uc.UC_PROT_READ)
        m.mem_protect(USABLE, PAGE+4096-USABLE, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        self.delivered = True

    def sram(self, m, pc, size, _):
        check(self.delivered and BASE <= pc < pc+size <= BASE+len(self.lab.image.text),
              "unexpected SRAM execution")
        if not self.entered:
            check(pc == BASE and m.reg_read(RA) == CALL+2 and m.reg_read(SP) == 0x4087e450
                  and m.reg_read(rv.UC_RISCV_REG_GP) == 0 and m.reg_read(rv.UC_RISCV_REG_MSTATUS) == 8
                  and m.reg_read(rv.UC_RISCV_REG_MIE) == 0
                  and m.reg_read(rv.UC_RISCV_REG_MTVEC) == 0x40001501, "ROM handoff")
            self.entered = True

    def start(self, m, pc, size, _):
        ready(m, self.lab.image)
        check(self.entered and not self.live and self.lab.cursor == PAGE and not self.lab.calls
              and not any(m.mem_read(USABLE, PAGE-USABLE))
              and m.mem_read(PAGE, 4096) == self.initial, "cold storage or early producer")
        self.live = True

    def memory(self, m, kind, addr, size, value, arg):
        if not self.delivered:
            return super().memory(m, kind, addr, size, value, arg)
        check(self.entered and (self.live or self.lab.cursor < PAGE), "early SRAM access")
        self.lab.memory(m, kind, addr, size, value, arg)

    def read(self, *args):
        check(not self.delivered, "app peripheral read")
        return super().read(*args)

    def write(self, *args):
        check(not self.delivered, "app peripheral write")
        return super().write(*args)

    def observe(self, expect=0):
        m, run = self.m, self.lab
        end = run.image.sym["park"]
        m.emu_start(RESET, end, timeout=15_000_000, count=35_000_000)
        check(not m.query(uc.UC_QUERY_TIMEOUT) and self.live and self.snapshot == self.words
              and m.reg_read(PC) == end and m.reg_read(ARGS[0]) == expect, "return or timeout")
        ready(m, run.image)
        check(not run.parts and run.cursor == PAGE, "partial startup or report")
        run.last_release = word(m, RELEASED)
        if expect == 0:
            check(len(run.receipts) == len(run.reports) == run.polls == len(run.turns)
                  == len(run.clocks), "missing turn")
        return run


class Retained(Run):
    """No producer: observe, but never replace the surviving page or fault word."""
    def opened(self, m, value):
        check(self.index == -1 and value == 1 and self.turns == [Slot(0)], "unexpected OPEN")
        self.index = 0
        self.current = self.turns[0]
        self.clocks.append(0)
        self.reads.append(0)


def control(rom, image):
    for fill in (0xa5, 0x5a):
        for seed in (0, fill):
            unused = bytes([seed])*4096
            boot = Cold(rom, Run(image, []), LEASE, fill, unused)
            idle = boot.observe(1)
            check(not idle.calls and not idle.staged and boot.m.mem_read(PAGE, 4096) == unused,
                  "missing header did work")

        source = Cold(rom, Run(image, [Slot(0)]), LEASE, fill)
        prior = source.observe()
        page = bytes(source.m.mem_read(PAGE, 4096))
        check(unpack_from("<12I", page) == (1, 1, 1, 0, 0, 1, 0, 1, 0, 1, 0, 0)
              and prior.staged == [(0, frame(DISCOVER, 2))], "unexpected source")
        for retained in (page, page[:48]+bytes(40)+page[88:]):
            boot = Cold(rom, Retained(image, [Slot(0)]), LEASE, fill ^ 255, retained)
            old = boot.observe()
            # Run matches the submitted buffer to the owned copy at the READY
            # store. Neither an old report nor a retained READY word suffices.
            check(old.staged == prior.staged and old.attempts == prior.attempts
                  and old.reports == [(0, 1, 0, 0)] and old.receipts == [0]
                  and old.calls == prior.calls and old.reads == [0]
                  and TOP-old.low == TOP-prior.low, "stale request not reproduced")

        live = Cold(rom, Run(image, [*lease(), Slot(21, request()), Slot(22, ASK)]),
                    LEASE, fill).observe()
        check(live.attempts[3:] == [(3, answer(8), True), (4, ANSWER, True)] and
              live.reports[-1] == (4, 5, BOUND, 1) and live.sessions == [1]*5
              and set(live.calls) == set(image.ports.values()) | {"poll"}
              and TOP-live.low == 97396, "active producer drift")
        print(f"{fill:#x}: two invalid headers, one live source, two new DISCOVER publications "
              "without a producer and one five-turn live control. SRAM only.")


if __name__ == "__main__":
    control(Path(sys.argv[1]), LeaseImage(Path(sys.argv[2])))
