"""One RV32 CPU, original C6 ROM, fixed Blood relay and one-shot report. No hardware."""
from collections import Counter, deque
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from
import sys

from beacon_capsule import seal
from beacon_console import Console, SAMPLES as USB_SAMPLES, STOPS, expected
from beacon_rv32 import CAUSE, CONF, SHA, TX, line
from beacon_stage import BASE, FENCE, HEADER, SOURCE, Observer, Pair
from c6_rom import BASE as RESET
from firstlight_rv32 import END, SRAM, Rejected, check, rv, uc
from rom_flash import Flash
from rom_inherited import FLAGGED
from rom_load import BUS, CALL, EXPECT, ORDER, SAMPLES, AppStack, Application, Boot
from rom_main import FLASH, RTC, TG0, TG1, UART, Main
from rom_relay import Chain
from rom_reset import PC, SP0
from supervised_cpu import QUIET

# Distinct reference for the direct control only. No previously pinned entry changes.
check(all(SHA not in d for d in (BUS, ORDER, EXPECT)), "duplicate direct input")
BUS[SHA] = "aa6023064591ee9c1a30fcc5dbf5033aa53584a0b643aa918f044fc3fa7e5f9a"
ORDER[SHA] = (2724, "03596adcbd3ba29c628cea3caa5b4cd49dbdb0c2a282d8e8e3f341717ec5c92a")
EXPECT[SHA] = (74, line())
FLASH_BUS = "ba3ac689029379c8db1bbe4740cfa36c6ed34518595dc2382bc84dc574c43b3f"
FLASH_ORDER = "dce7e47328ba49b35ab086c4b2bd82ca0ec00e65e06d8466a40f5f401d923f5a"


def flash_reads():
    def words(lo, hi, pc=0x40030D18):
        return [(i, 4, pc) for i in range(lo, hi, 4)]

    return (words(0, 24)+words(0, 32)+words(32, 816, 0x4001B0BA)
            + words(816, 824)+words(824, 1640, 0x4001B0BA)
            + [(1647, 1, 0x4001AE6C)]+words(1640, 1648)+words(1648, 1680, 0x40030C38))


def attach(boot, flag, mode):
    check(flag in (0, 1), "bad reset flag")
    if flag:
        check(boot.io[0] == ("r", CAUSE, 1) and boot.words[CAUSE] == 1, "reset fixture")
        boot.usb = FLAGGED
        boot.io[0] = ("r", CAUSE, 0x21)
        boot.words[CAUSE] = 0x21
    for _, addr, _ in QUIET:
        if addr not in boot.words:
            boot.words[addr] = SAMPLES[addr]
    boot.console = Console(mode, flag)
    boot.app.expected, boot.app.code = expected(mode, flag)


def console_read(boot, addr, size):
    value = boot.console.sample(addr) if addr in USB_SAMPLES else boot.words[addr]
    return boot.app.sample(addr, size, value)


def console_write(boot, addr, size, value):
    boot.app.access("w", addr, size, value)
    boot.console.submit(addr, value)


class Direct(Boot):
    def __init__(self, rom, app, fill, flag):
        super().__init__(rom, app, SHA, fill)
        check(sha256(self.flash.raw).hexdigest() ==
              "706c84ec42b88030f2ea890c23c740e1141286d41c0a9f73582dda2f77660710",
              "direct encoding")
        attach(self, flag, "ready")

    def transfer(self, *args):
        super().transfer(*args)
        self.console.inherit(self.bus, self.flash.bus, direct=True)
        self.snapshot = self.words.copy()

    def read(self, m, offset, size, page):
        if self.arrived:
            return console_read(self, page+offset, size)
        return super().read(m, offset, size, page)

    def write(self, m, offset, size, value, page):
        if self.arrived:
            return console_write(self, page+offset, size, value)
        return super().write(m, offset, size, value, page)

    def observe(self):
        self.run(250000)
        check(self.arrived and self.stack.written and self.snapshot == self.words, "direct control")
        self.app.complete()
        self.console.finish(self.app.result)
        return self.app.result


class Joined(Chain):
    """Reuse the ROM and handoff observers, never emulate a jump or write the PC."""
    def __init__(self, rom, pair, fill, flag=0, mode="ready", fault=None):
        Main.__init__(self, rom, poison=fill)
        self.inputs = pair
        raw, self.segments = seal(pair)
        self.operations = deque((op, addr+i, offset+i, unpack_from("<I", data, i)[0])
                                for addr, offset, data in self.segments
                                for op in (b"w", b"r") for i in range(0, len(data), 4))
        self.low = SP0
        self.delivered = self.in_stage = False
        self.snapshot = None
        m = self.m
        self.flash = Flash(m, raw, self.words, None)
        m.hook_add(uc.UC_HOOK_CODE, self.selected_flash, None, FLASH, FLASH)
        m.hook_add(uc.UC_HOOK_CODE, self.transfer, None, CALL, CALL)
        m.hook_add(uc.UC_HOOK_BLOCK, self.sram, None, SRAM, END-1)
        self.witness = Observer(m, pair, fault=fault)
        self.stack = AppStack(m, pair.app.stack_top)
        self.app = Application(m, pair.app, SHA)
        attach(self, flag, mode)

    def transfer(self, m, pc, size, arg):
        check(not self.before_loader and not self.delivered and size == 2
              and m.reg_read(rv.UC_RISCV_REG_A5) == BASE, "ROM entry")
        check(not self.operations and self.low == 0x4087e310 and self.flash.reads == flash_reads(),
              "unfinished two-segment copy")
        check((self.flash.count, self.flash.trace.hexdigest()) == (3790, FLASH_ORDER)
              and self.flash.complete() == FLASH_BUS and self.delays == [0x400175F0, 0x40017600],
              "ROM stream drift")
        log = b"SPIWP:0xee\r\nmode:DIO, clock div:2\r\n"
        for addr, _, data in self.segments:
            check(m.mem_read(addr, len(data)) == data, "bad ROM bytes")
            log += f"load:{addr:#x},len:{len(data):#x}\r\n".encode()
        for port in (UART, TX):
            out = bytes(v for op, a, v, _ in self.flash.bus if op == b"w" and a == port)
            check(out == log+b"entry 0x40820000\r\n", "ROM output")
        check(self.words[RTC] == 0x13214 and self.words[RTC+4] == 200000
              and self.words[TG0] == self.words[TG1] == 0x4c000, "watchdog changed")
        check(self.words.keys() & USB_SAMPLES == {CONF}, "unexpected inherited input")
        self.console.inherit(self.bus, self.flash.bus, direct=False)
        self.snapshot = self.words.copy()
        m.mem_protect(BASE, 4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_protect(HEADER, 4096, uc.UC_PROT_READ)
        self.delivered = True

    def read(self, m, offset, size, page):
        if not self.delivered:
            return super().read(m, offset, size, page)
        check(self.stack.live and self.witness.arrived, "relay MMIO read")
        return console_read(self, page+offset, size)

    def write(self, m, offset, size, value, page):
        if not self.delivered:
            return super().write(m, offset, size, value, page)
        check(self.stack.live and self.witness.arrived, "relay MMIO write")
        return console_write(self, page+offset, size, value)

    def observe(self, refusal=None):
        code = super().observe(refusal)
        if refusal is None:
            self.console.finish(code)
        else:
            check(not self.console.app_data and not self.console.app_flush, "USB after relay stop")
        return code


def record(boot, expected):
    pcs = []
    boot.m.hook_add(uc.UC_HOOK_CODE, lambda m, pc, *_: pcs.append(pc))
    check(boot.observe() == 74 + boot.console.flag and boot.app.index == 42, "report result")
    check(sha256(pack(f"<{len(pcs)}I", *pcs)).hexdigest() == expected, "instruction drift")
    # The park hook stops before this recorder sees the park instruction.
    at = boot.app.image.sym["park"]
    check(pcs[-1] == SRAM+0x110 and boot.m.mem_read(pcs[-1], 2) == b"\x82\x80"
          and at not in pcs and boot.m.reg_read(PC) == at, "recording boundary")
    return pcs


def compare(rom, pair, app, fill, counts):
    reports = []
    for flag in (0, 1):
        direct = Direct(rom, app, fill, flag)
        joined = Joined(rom, pair, fill, flag)
        a = record(direct, "2636d2fa5508f8b4393e0a00e748e9e8e8c41bd0321432bf5a7391297f0e0132")
        b = record(joined, "7cdc0b749e95f911319d3c76963417f834e326fd8eeb551d9d7d1e23b8b7db42")
        check(len(a) == 67661 and len(b) == 180608 and a.index(SRAM) == 67057 and
              b.index(BASE) == 80414 and b.index(SRAM) == 180004, "handoff lengths")
        check(a[67056] == b[80413] == CALL and
              b[180001:180005] == [FENCE, FENCE+4, FENCE+8, SRAM], "transfer route")
        check(a[-604:] == b[-604:] and direct.console.pending == joined.console.pending,
              "different app instruction paths or packets")
        check(len(joined.flash.reads) == 427 and len(direct.flash.reads) == 223,
              "wrong loader reads")
        reports.append(joined.console)
        counts.update(("direct", "joined"))
    clear, flagged = reports
    check(clear.requests == flagged.requests and clear.pending != flagged.pending,
          "difference did not come from application")
    print(f"{fill:#x}: same 8 ROM packets; {clear.pending!r} vs {flagged.pending!r}; "
          "67661 direct / 180608 relayed; same last 604 PCs.")


def failures(rom, pair, fill, counts):
    # Independent inventory: a deleted fixture must fail the suite, not just
    # reduce the printed number of cases.
    initial = {"clock", "enabled", "no-empty", "uncommitted", "pending", "busy0"}
    later = {"stale", "busy1", "busy2", "busy3", "busy4", "busy5", "busy6"}
    check(STOPS.keys() == initial | later, "missing console profile")
    for flag in (0, 1):
        for mode in STOPS:
            boot = Joined(rom, pair, fill, flag, mode)
            code = boot.observe()
            check(code == (72 if mode in initial else 73), "unexpected refusal")
            counts[code] += 1
        # The app sees precisely the same return code as a pending packet.
        lost = Joined(rom, pair, fill, flag, "lost-submit")
        check(lost.observe() == 74+flag, "application cannot infer delivery")
        counts["lost-submit"] += 1
    for mode, message in (("unknown-owner", "unproved writer"), ("false-free", "undrained ROM")):
        bad = Joined(rom, pair, fill, mode=mode)
        try:
            bad.observe()
        except Rejected as exc:
            check(str(exc) == message and bad.app.entered and bad.app.result is None
                  and bad.app.index == 12 and not bad.console.app_data and not bad.console.app_flush,
                  "wrong observer cut")
            counts[mode] += 1
        else:
            raise AssertionError("observer missed unsafe write")

    for result, index, addr in [(1, 0, HEADER), (2, 0, SOURCE),
                                (3, pair.compare, SRAM+pair.span-4),
                                (4, pair.copy, SOURCE+pair.span-4), (5, pair.final, HEADER+28)]:
        stopped = Joined(rom, pair, fill, fault=(index, addr, 1))
        stopped.observe(result)
        check(stopped.witness.writes == (pair.count if result > 2 else 0), "wrong copy extent")
        counts["relay"] += 1
    late = Joined(rom, pair, fill, fault=(pair.final, SRAM, 1))
    try:
        late.observe()
    except Rejected as exc:
        check(str(exc) == "late destination change" and not late.app.entered
              and late.witness.result is None, "wrong late guard")
        counts["late"] += 1
    else:
        raise AssertionError("observer missed late corruption")
    print(f"{fill:#x}: {2*len(STOPS)} console refusals; two lost final strobes; "
          "five loader stops; two console and one late SRAM observer cuts.")


def verify(rom, stage, app):
    pair = Pair(stage, app)
    counts = Counter()
    for fill in (0xa5, 0x5a):
        compare(rom, pair, app, fill, counts)
        failures(rom, pair, fill, counts)
    check(counts == {"direct": 4, "joined": 4, 72: 24, 73: 28, "lost-submit": 4,
                     "unknown-owner": 2, "false-free": 2, "relay": 10, "late": 2},
          "incomplete joined outcomes")
    print(sum(counts.values()), "reset-origin runs; 24 stops before first byte, 28 after a prefix.")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
