"""Normal C6 flash selection from ROM reset. No attached device or flash image."""
import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack

from c6_rom import BASE, symbol
from firstlight_rv32 import END, check, rv, uc
from rom_reset import CAUSE, MAIN, MATRIX, PC, PLIC, SP, SP0, STRAP, Reset

FLASH = 0x4001AC7E
USB, FIFO, UART, SYNC, EMPTY = 0x6000F000, 0x6000F004, 0x60000000, 0x60000098, 0x60002170
RTC, TG0, TG1 = 0x600B1C00, 0x60008048, 0x60009048
RA = rv.UC_RISCV_REG_RA
BOTH = {
    PLIC, PLIC+4, 0x6000000C, 0x60000014, 0x60000020, 0x60000024, SYNC,
    0x60002008, 0x60002010, 0x60002018, 0x6000201C, 0x60002020, 0x60002024,
    0x60002028, 0x6000202C, 0x60002034, 0x6000203C, 0x60003008, 0x60003010,
    0x60003018, 0x600030A4, FIFO, 0x60090044, 0x60090048, 0x60090064, 0x60090068,
    0x6009006C, 0x60090074, 0x60090078, 0x6009007C, 0x60091020, 0x60096000,
    0x60096004, 0x60096018, 0x6009601C, 0x60096100, 0x600B00E4, 0x600B102C, 0x600C8004,
}
READ = BOTH | {0x6000001C, EMPTY, STRAP, 0x60096110, 0x60096118, 0x60096FFC, CAUSE,
               0x600B0830, 0x600B083C, 0x600B1010, 0x600B1C1C, 0x600C2048}
WRITE = BOTH | {PLIC+36, UART, 0x60000010, 0x60000088, 0x60002014, 0x60003014, USB,
                0x600100AC, 0x600C2044}
PAGES = {addr & ~4095 for addr in READ | WRITE}
# SHA-256 of ordered <operation, address, value, issuing PC> from main to loader entry.
TRACES = {
    True: (733, 324, 0, "88a567bbb729ddb8f5998fca32c6d324ac4456edb848552654af0a1efe36164f"),
    False: (783, 229, 100, "9ea05de66c94827061333e1cb854abf411540485ea69b084fd9128ccefedc5a6"),
}


class Main(Reset):
    def __init__(self, rom, *, usb=True, stuck=None, poison=0xA5):
        super().__init__(rom, poison=poison)
        check(symbol(self.elf, "ets_run_flash_bootloader") == FLASH, "unexpected selection")
        self.usb, self.stuck = usb, stuck
        self.bus, self.delays, self.written = [], [], set()
        self.before_loader = True
        self.words = {a: 0 for a in READ}
        self.words.update({STRAP: 12, CAUSE: 1, EMPTY: 0 if stuck == EMPTY else 1 << 31,
                           FIFO: 2 if usb else 0, 0x600B1010: 0x00280028, 0x600B1C1C: 300 << 20,
                           RTC: 0x13214, RTC+4: 200000, TG0: 0x4C000, TG1: 0x4C000})
        # Carry the prefix's exact completed writes forward. Other inputs
        # are scripted samples, not a power-on register specification.
        self.words.update({a: value for kind, a, value in self.io if kind == "w"})
        mapped = {PLIC, CAUSE & ~4095, STRAP & ~4095, MATRIX[0] & ~4095}
        for page in sorted(PAGES - mapped):
            self.m.mmio_map(page, 4096, self.read, page, self.write, page)
        self.m.hook_add(uc.UC_HOOK_CODE, lambda *_: self.at_main(), None, MAIN, MAIN)
        # CPU pages extend past actual ELF contents. Do not silently supply
        # bytes from those gaps, or execute a reconstructed initializer.
        m = self.m
        m.hook_add(uc.UC_HOOK_BLOCK, self.rom_block, None, BASE, 0x4004FFFF)
        m.hook_add(uc.UC_HOOK_MEM_READ, self.rom_read, None, BASE, 0x4004FFFF)

    @staticmethod
    def rom_block(m, pc, n, arg):
        check(0 < n and (BASE <= pc < pc + n <= 0x40041EA8
                         or 0x40042184 <= pc < pc + n <= 0x40042196),
              "execution outside ROM instructions")

    @staticmethod
    def rom_read(m, kind, addr, size, value, arg):
        check(BASE <= addr < addr + size <= 0x400421DA
              or 0x400421DC <= addr < addr + size <= 0x400425A0
              or 0x40048400 <= addr < addr + size <= 0x4004E3A8,
              f"unexplained ROM read {addr:#x}/{size}")

    def exception(self, m, number, arg):
        if self.before_main:
            return super().exception(m, number, arg)
        site = m.reg_read(PC) - 4
        word = int.from_bytes(m.mem_read(site, 4), "little")
        rd = {0x400175F0: 14, 0x40017600: 15}.get(site)
        check(number == 2 and rd and word == 0x80202073 | (rd << 7), "not a delay read")
        self.delays.append(site)
        m.reg_write(rv.UC_RISCV_REG_X0 + rd, (4096 * len(self.delays)) & 0xFFFFFFFF)

    def memory(self, m, kind, addr, size, value, arg):
        if self.before_main:
            return super().memory(m, kind, addr, size, value, arg)
        if not self.before_loader:
            return
        check(0x4087C610 <= addr < addr + size <= END, "outside ROM workspace")
        span = range(addr, addr + size)
        if kind == uc.UC_MEM_WRITE:
            self.written.update(span)
        else:
            for a in span:
                if a < SP0 or 0x4087F318 <= a < 0x4087F464 or 0x4087FAB0 <= a < 0x4087FCE8:
                    check(a in self.written, "dirty SRAM read")

    def read(self, m, offset, size, page):
        if self.before_main:
            return super().read(m, offset, size, page)
        a = page + offset
        check(size == 4 and a in READ, f"unexpected boot read {a:#x}")
        v = self.words[a]
        self.bus.append((b"r", a, v, m.reg_read(PC)))
        return v

    def write(self, m, offset, size, value, page):
        if self.before_main:
            return super().write(m, offset, size, value, page)
        a = page + offset
        check(size == 4 and a in WRITE, f"unexpected boot write {a:#x}")
        self.bus.append((b"w", a, value, m.reg_read(PC)))
        if a == FIFO:
            return  # ready/busy is a host assumption, not reflected WR_DONE
        if a == SYNC and self.stuck != SYNC:
            value &= ~1
        self.words[a] = value

    def selected(self):
        m = self.m
        check(not self.before_main and self.before_loader and m.reg_read(PC) == FLASH
              and m.reg_read(SP) == 0x4087E5F0 and m.reg_read(RA) == 0x40018BD0,
              "selection state")
        check(m.reg_read(rv.UC_RISCV_REG_MSTATUS) == 8 and m.reg_read(rv.UC_RISCV_REG_MIE) == 0
              and m.reg_read(rv.UC_RISCV_REG_MTVEC) == 0x40001501, "trap or interrupt state")
        read, write, delay, digest = TRACES[self.usb]
        check(len(self.bus) == read + write and sum(op == b"r" for op, *_ in self.bus) == read
              and len(self.delays) == delay, "unexpected boot events")
        raw = b"".join(pack("<cIII", *row) for row in self.bus)
        check(sha256(raw).hexdigest() == digest, "boot bus drift")
        uart, usb = (bytes(v for op, a, v, _ in self.bus if op == b"w" and a == addr)
                     for addr in (UART, USB))
        check(len(uart) == 95 and b"SPI_FAST_FLASH_BOOT" in uart and usb == (uart if self.usb else b""),
              "console output")
        check(self.words[RTC] == 0x13214 and self.words[TG0] == self.words[TG1] == 0x4C000
              and not any(a in (RTC, TG0, TG1) for _, a, _, _ in self.bus), "watchdog state")
        check(len(self.written) == (315 if self.usb else 319)
              and min(self.written) == 0x4087E4D0, "ROM main data path")
        self.before_loader = False


def verify(rom):
    for usb in (True, False):
        for poison in (0xA5, 0x5A):
            r = Main(rom, usb=usb, poison=poison)
            r.m.emu_start(BASE, FLASH, count=600000, timeout=3000000)
            check(not r.m.query(uc.UC_QUERY_TIMEOUT), "selection timeout")
            r.selected()
    for reg, pc, value in ((SYNC, 0x4002931C, 1), (EMPTY, 0x40024A16, 0)):
        r = Main(rom, stuck=reg)
        r.m.emu_start(BASE, FLASH, count=160000, timeout=3000000)
        check(not r.m.query(uc.UC_QUERY_TIMEOUT) and r.m.reg_read(PC) != FLASH
              and r.bus[-512:] == [(b"r", reg, value, pc)] * 512, "missing polling stall")
    print("4 ROM reset-to-flash selections: 1,057 or 1,012 main accesses."
          " UART and SPI polling stalls observed. No image loaded.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rom", type=Path)
    verify(parser.parse_args().rom)
