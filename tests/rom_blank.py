"""Observe the original ROM on a synthetic blank header, only to its next WAKE."""
from pathlib import Path
import sys

from c6_rom import BASE
from firstlight_rv32 import END, SRAM, check, uc
from rom_flash import CMD, WAKE, Flash
from rom_load import CALL
from rom_main import FLASH, UART, USB, Main
from rom_reset import PC

PREFIX = {
    0xff: "0b55c4a3a9f440838f5817b6a5d7ba94e62c30b93c37fb9d05603c902211b217",
    0: "039b610611dadfdf24f0cd6c26e70f3695139bb3e4d6714e5582bafffd46dd0f",
}


class Blank(Main):
    def __init__(self, rom, value, fill):
        super().__init__(rom, poison=fill)
        self.retry = False
        self.value = value
        self.flash = Flash(self.m, bytes([value])*2192, self.words, None)
        self.m.hook_add(uc.UC_HOOK_CODE, self.begin, None, FLASH, FLASH)
        self.m.hook_add(uc.UC_HOOK_CODE, self.unexpected, None, CALL, CALL)
        self.m.hook_add(uc.UC_HOOK_BLOCK, self.unexpected, None, SRAM, END-1)

    @staticmethod
    def unexpected(*args):
        raise AssertionError("transfer from blank input")

    def begin(self, *_):
        self.selected()
        self.flash.active = True

    def memory(self, m, kind, addr, size, value, arg):
        if self.before_loader:
            return super().memory(m, kind, addr, size, value, arg)
        check(0x4087E330 <= addr < addr+size <= END, "non-workspace data on blank input")

    def read(self, m, offset, size, page):
        if self.before_loader:
            return super().read(m, offset, size, page)
        return self.flash.read(m, page+offset, size)

    def write(self, m, offset, size, value, page):
        if self.before_loader:
            return super().write(m, offset, size, value, page)
        if page+offset == CMD and value == WAKE and self.flash.reads:
            check(size == 4 and m.reg_read(PC) == 0x400242DC, "unexpected retry")
            self.retry = True
            m.emu_stop()  # stop at the second request; no response is provided
            return
        self.flash.write(m, page+offset, size, value)

    def verify(self):
        self.m.emu_start(BASE, 0, count=150000, timeout=5_000_000)
        check(not self.m.query(uc.UC_QUERY_TIMEOUT) and self.retry and not self.before_loader
              and not self.flash.digest.message and self.flash.count == 802
              and self.flash.trace.hexdigest() == PREFIX[self.value], "unexpected blank trace")
        check(self.flash.reads == [(0, 4, 0x40030D18), (4, 4, 0x40030D18), (0, 4, 0x4001ABD8)],
              "blank read window")
        line = f"invalid header: 0x{self.value * 0x01010101:08x}\r\n"
        for port in (UART, USB):
            out = bytes(v for op, a, v, _ in self.flash.bus if op == b"w" and a == port)
            check(out == line.encode(), "missing ROM error")


if __name__ == "__main__":
    for value in PREFIX:
        for fill in (0xa5, 0x5a):
            Blank(Path(sys.argv[1]), value, fill).verify()
    print("Four blank ROM prefixes: invalid header, no transfer before the second WAKE request.")
