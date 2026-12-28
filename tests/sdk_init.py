"""Constrained, synthetic C6 power-on inputs to the pinned v5.5.7 second stage."""
from struct import pack, unpack

from firstlight_rv32 import check, rv
from sdk_load import A0, CONFIG, CONTENT, INDEX, Loader, PC, SP
from sdk_regions import Requests
from sdk_watchdog import ENABLE, FLASHBOOT, INIT, LOCK, OPEN, RTC, STAGE, TG0

ENTRY = 0x4086B91A
BSS, BSS_SIZE = 0x40875610, 0x118
DESCRIPTOR, UART = 0x4087F000, 0x4087F100
SLOW, XTAL, SWD, SWD_LOCK = 0x600B0400, 0x600B1010, 0x600B1C1C, 0x600B1C20
PLL, SPI, DATA = 0x600AF818, 0x60003000, 0x60003058
ROUTE, CLEAR = 0x6009116C, 0x60091028
# Exact early-init footprint, not a general register emulator. Unspecified
# bits read zero or the last bus word, not silicon reset defaults.
BOTH = {
    CONFIG, SPI, PLL, SLOW, XTAL, SWD,
    0x60002010, 0x60002018, 0x60003008, 0x60003018, 0x6000301C,
    0x60003020, 0x60003024, 0x60003028,
    0x6000E000, 0x6000E004, 0x6000E018, 0x6000E040, 0x6000E044, 0x6000E048,
    0x6000E04C, 0x6000E054, 0x6000E058, 0x6000E05C, 0x6000E060, 0x6000E064, 0x6000E068,
    0x60090044, 0x6009601C, 0x60096080, 0x60096084, 0x60096088, 0x60096100,
    0x60096110, 0x60096118, 0x600A980C, 0x600AF010, 0x600AF018, 0x600AF020,
    0x600AF804, 0x600B000C, 0x600B0028, 0x600B005C, 0x600B009C, 0x600B00AC,
    0x600B00CC, 0x600B00D0, 0x600B00DC, 0x600B0154, 0x600B0164, 0x600B0418,
    0x600B041C, 0x600B1C2C, 0x600B1C30, 0x600B2C04, 0x600B2C0C, 0x600B2C28,
    0x600B2C2C, 0x600C8004,
}
READS = BOTH | {DATA, 0x60002008, 0x600AF820, 0x600B0834, 0x600B0850, 0x600C2074, 0x600C8134}
WRITES = BOTH | {INDEX, CONTENT, SPI + 4, CLEAR, SWD_LOCK, 0x600AF81C, 0x600C2044}
# Opcode, address, MISO bits, response. A synthetic part with clear status.
# RDID, SFDP, RESUME, two status reads and write-disable only.
SERIAL = [(0x9F, 0, 24, 0x1640EF), (0x5A, 16, 8, 255), (0x7A, 0, 0, 0),
          (5, 0, 8, 0), (0x35, 0, 8, 0), (4, 0, 0, 0)]
PARAMS = (0xEF4016, 4 << 20, 65536, 4096, 256, 65535)
WDT = [(OPEN, RTC), (FLASHBOOT, RTC, 0), (LOCK, RTC), (INIT, RTC, 0, 0, 0),
       (OPEN, RTC), (STAGE, RTC, 0, 1224000, 4), (ENABLE, RTC), (LOCK, RTC),
       (OPEN, TG0), (FLASHBOOT, TG0, 0), (LOCK, TG0)]
ARGC = {OPEN: 0, LOCK: 0, FLASHBOOT: 1, INIT: 3, STAGE: 3, ENABLE: 0}
CYCLES = {0x4086C430: 0x7E202573, 0x4086C448: 0x7E251073, 0x4086EF3E: 0x7E202473,
          0x4086F5A4: 0x7E202773, 0x4086F5B0: 0x7E2027F3}


class CPU(Requests):
    """Also handle five exact C6 clock instructions, without a PC write."""
    def __init__(self, m):
        super().__init__(m)
        self.counter = 16384
        self.scale = []

    def custom(self, m, number, arg):
        site = m.reg_read(PC) - 4
        if site not in CYCLES:
            return super().custom(m, number, arg)
        word = CYCLES[site]
        check(number == 2 and self.pending is None and m.mem_read(site, 4) == pack("<I", word),
              "unexpected cycle exception")
        if site == 0x4086C448:
            check(self.scale == [16384] and m.reg_read(A0) == 32768, "wrong 40 -> 80 MHz scale")
            self.counter = m.reg_read(A0)
            self.scale.append(self.counter)
        else:
            if site == 0x4086C430:
                self.scale.append(self.counter)
            else:
                self.counter += 4096  # logging and delay loops only
            m.reg_write(rv.UC_RISCV_REG_X0 + ((word >> 7) & 31), self.counter)


class Peripherals:
    def __init__(self, xtal, stuck):
        self.words = {SLOW: 4, XTAL: xtal, SWD: 300 << 20, 0x600AF018: 4, 0x600C8004: 3}
        self.stuck = stuck
        self.reads, self.writes = set(), set()
        self.count = self.commands = self.polls = 0
        self.mmu, self.swd = [], []

    def read(self, addr, size):
        check(size == 4 and addr in READS, f"early read {addr:#x}")
        self.reads.add(addr)
        self.count += 1
        value = self.words.get(addr, 0)
        if (addr == PLL and value & 8) or (addr == SPI and value):
            self.polls += 1
            if addr != self.stuck:
                return value | (1 << 24) if addr == PLL else 0
        return value

    def write(self, loader, addr, size, value):
        check(size == 4 and addr in WRITES, f"early write {addr:#x}")
        self.writes.add(addr)
        self.count += 1
        if addr in (INDEX, CONTENT):
            self.mmu.append((addr, value))
            return Loader.write(loader, loader.m, 0, size, value, addr)
        if addr == CONFIG:
            check(not value and loader.cache, "initial page size")
        elif addr == SPI:
            self.command(value)
        elif addr in (SWD, SWD_LOCK):
            self.swd.append((addr, value))
        elif addr == CLEAR:
            check(value == 1 << 16, "console touched unexpected GPIO")
            return  # W1TC of GPIO16, not a persistent word
        self.words[addr] = value

    def command(self, value):
        check(value == 1 << 18 and self.commands < len(SERIAL), "unexpected SPI command")
        op, address, bits, result = SERIAL[self.commands]
        check(self.words[SPI + 0x20] == 0x70000000 | op, "unexpected SPI opcode")
        mode = 0x80000000 if not bits else 0xF0000000 if address else 0xB0000000
        dummy = 0x5C00002C if address else 0xFC000024 if bits else 0xFC000000
        check((self.words[SPI + 4], self.words[SPI + 8], self.words[SPI + 0x18],
               self.words[SPI + 0x1C], self.words[SPI + 0x24], self.words[SPI + 0x28])
              == (address, 1 << 21, mode, dummy, 0, max(0, bits - 1)), "unexpected SPI frame")
        self.words[DATA] = result
        self.commands += 1

    def verify(self):
        check(self.count == 1089 and self.reads == READS and self.writes == WRITES, "early footprint")
        check(self.commands == len(SERIAL), "incomplete SPI startup")
        clear = [item for i in range(256) for item in ((INDEX, i), (CONTENT, 0))]
        check(self.mmu == clear + [(INDEX, 255), (CONTENT, 0x200)], "unexpected initial mappings")
        check(self.swd == [(SWD_LOCK, 0x50D83AA1), (SWD, 0x12C40000), (SWD_LOCK, 0)], "SWD")


class Calls:
    """Model the small set of ROM return values used before partition selection."""
    def __init__(self):
        self.simple, self.watch, self.copies = [], [], []
        self.count = 0

    def call(self, loader, m, pc, size, arg):
        op = pc - 0x40000000
        sp = m.reg_read(rv.UC_RISCV_REG_SP)
        check(SP - 512 <= sp <= SP - 192 and not sp % 16, "early ROM stack")
        args = tuple(m.reg_read(A0 + i) for i in range(6))
        a, b, c, d = args[:4]
        self.count += 1
        if op in ARGC:
            check(sp <= a <= sp + 16 and not a % 4, "WDT context location")
            context = unpack("<II", m.mem_read(a, 8))
            self.watch.append((op, context, *args[1:1 + ARGC[op]]))
            check(self.watch == WDT[:len(self.watch)], "unexpected watchdog request")
        elif op == 0x9CC:  # __udivdi3; rv32 ILP32 register pairs
            check((a, b, c, d) == (16384 * 80, 0, 40, 0), "clock ratio")
            m.reg_write(A0, a // c)
            m.reg_write(A0 + 1, 0)
            return
        elif op == 0xB4:
            check(a == 3, "console selection")
            m.reg_write(A0, UART)
            return
        elif op == 0x160:
            check(args == PARAMS and not loader.cache and
                  m.mem_read(DESCRIPTOR, 4) == pack("<I", a), "flash descriptor")
            m.mem_write(DESCRIPTOR, pack("<6I", *PARAMS))
        elif op == 0x4AC:
            self.copies.append(c)
            check(a == sp + 16 and (b == sp + 20 if c else b == DATA), "SPI buffer")
            if c:
                return Loader.rom(loader, m, pc, size, arg)
            return  # zero-length memcpy; already returns its destination
        elif op == 0x4A8:
            check((a, b, c) == (BSS, 0, BSS_SIZE) and m.mem_read(a, c) == b"\xa5" * c,
                  "SDK BSS clear")
            return Loader.rom(loader, m, pc, size, arg)
        elif op in (0x018, 0x028, 0x044, 0x690, 0x694):
            if op == 0x018:
                check(a == 0, "reset source CPU")
            if op == 0x028:
                check(0x40875790 <= a < 0x40876E04, "early log format")
            if op in (0x690, 0x694):
                check(a == int(op == 0x690), "early cache argument")
            return Loader.rom(loader, m, pc, size, arg)
        else:
            counts = {0x178: 2, 0x1D0: 2, 0x78: 1, 0x40: 1, 0x48: 1, 0x6D8: 3,
                      0x84: 1, 0x30: 1, 0x634: 0, 0x704: 2, 0x110: 1}
            check(op in counts, f"unknown early ROM {pc:#x}")
            self.simple.append((op, *args[:counts[op]]))
        m.reg_write(A0, 0)

    def verify(self):
        check(self.watch == WDT and self.copies == [3, 1, 0, 1, 1, 0], "missing WDT/SPI requests")
        check(self.count == 64 and self.simple == [
            (0x178, 1, 0), (0x178, 1, 1), (0x1D0, 0, 1), (0x1D0, 1, 1),  # flash clocks
            (0x78, 0), (0x78, 0), (0x40, 10), (0x48, 80), (0x40, 50), (0x40, 3), (0x40, 300),
            (0x78, 0), (0x6D8, 56, 6, 0), (0x84, 3), (0x30, 0), (0x634,),  # console, cache
            *((0x704, pin, 1) for pin in (29, 25, 30, 24, 28, 26)),
            (0x110, DESCRIPTOR), (0x110, DESCRIPTOR),
        ], "unexpected early ROM transcript")
