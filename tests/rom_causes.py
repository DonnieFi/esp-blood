"""Original ROM and read-only LED refusal. Modeled causes, not silicon guarantees."""
from array import array
from hashlib import sha256
from pathlib import Path
from struct import pack
import sys

from c6_rom import BASE as RESET
from direct_owned import ELF
from firstlight_rv32 import END, SRAM, check, rv, uc
from rom_inherited import FLAGGED
from rom_load import Boot, CALL, EXPECT
from rom_main import FLASH, RA, RTC, TG0, TG1, UART, USB
from rom_reset import CAUSE, PC, SP, initialize

WDT = {
    9: ("LP_WDT_HPSYS", 1096, 762, 315),
    13: ("LP_WDT_CPU", 1080, 750, 315),
    16: ("LP_WDT_SYS", 1088, 756, 316),
}
TRACE = {
    0x9: "58aee9b12ca7dcd2808b11424d91673b97fb8dc8124a2b76c405ee35d957a5eb",
    0xd: "b65378717a3ef6fce0b62f8f6f316d4d4c984b83d8b125341a888c4028ea8b95",
    0x10: "b9241510ebdab82ba2992b2c29a18518e773b738aa3c914e090bdbdc18ca76f9",
    0x29: "5c0c29a919edaa1d97e74ee4cf40d4c5a40a1ddb742c7b492b79e3198517df54",
    0x2d: "be36ead5b23c2f4040eac8964a497c5f2050262c511b931e8ffc04983f150cfe",
    0x30: "30364624ad294c867ef42e9abd476ffb01565319970474415b8a0cfed1823565",
}
# Hooks run at instruction entry. The earlier park hook stops the emulator
# before the recorder sees park; these counts end with the preceding return.
ROUTES = {
    0x1: (121395, 121667, "7552bb9ea4a980e859d447f3b43be754cd4bcea7d3919d4c280b604a92d09aba"),
    0x21: (121395, 121637, "fe09390d0cbcb7008d316846acddaabf38768b82d49d6defdaf72ad5e6d759e1"),
    0x9: (122707, 122949, "00cbb345557b82df28fb6df494851b4307e7b8fcef587ef2197e3e93fefe335c"),
    0xd: (122181, 122423, "5a690e64b6e7e879fde749027862816d38e734d7688f0bdee26c5e5a49b9fa11"),
    0x10: (122564, 122806, "4390c6ff8fbe5e981c345d7bb849ac7149a8267b0d427e2082010404f4413153"),
}
PROFILE = {RTC: 0x13214, RTC+4: 200000, TG0: 0x4c000, TG1: 0x4c000}


class Attempt(Boot):
    """Supply the same cause from the first instruction. Do not repair a failed check."""
    def __init__(self, rom, app, fill, cause=1, retained=None):
        super().__init__(rom, app, ELF, fill)
        check(cause in (1, 33) or cause in TRACE, "unreviewed reset")
        self.cause = cause
        self.pcs = array("I")
        self.m.hook_add(uc.UC_HOOK_CODE, self.record)
        if retained is not None:
            check(len(retained) == END-SRAM, "retained SRAM extent")
            self.m.mem_write(SRAM, retained)
            self.expected, stores = initialize(self.m, self.elf, retained)
            check(stores == self.stores, "different ROM initializers")
        if cause == 33:
            self.usb = FLAGGED
        if cause != 1:
            check(self.io[0] == ("r", CAUSE, 1) and self.words[CAUSE] == 1, "reset cause")
            self.io[0] = ("r", CAUSE, cause)
            self.words[CAUSE] = cause
            reads = EXPECT[ELF][1]
            i, = (i for i, row in enumerate(reads) if row == ("r", CAUSE, 1))
            self.app.expected = reads[:i]+[("r", CAUSE, cause)]

    def record(self, m, pc, size, arg):
        self.pcs.append(pc)

    def selected(self):
        if self.cause not in TRACE:
            return super().selected()
        m = self.m
        check(not self.before_main and self.before_loader and m.reg_read(PC) == FLASH
              and m.reg_read(SP) == 0x4087e5f0 and m.reg_read(RA) == 0x40018bd0,
              "watchdog selection state")
        check(m.reg_read(rv.UC_RISCV_REG_MSTATUS) == 8 and not m.reg_read(rv.UC_RISCV_REG_MIE)
              and m.reg_read(rv.UC_RISCV_REG_MTVEC) == 0x40001501, "watchdog CPU state")
        low = self.cause & 31
        label, events, reads, stores = WDT[low]
        check(len(self.bus) == events and sum(k == b"r" for k, *_ in self.bus) == reads
              and not self.delays and len(self.written) == stores and min(self.written) == 0x4087e4d0,
              "watchdog ROM event counts")
        trace = b"".join(pack("<cIII", *row) for row in self.bus)
        check(sha256(trace).hexdigest() == TRACE[self.cause], "watchdog ROM trace")
        banner = b"ESP-ROM:esp32c6-20220919\r\nBuild:Sep 19 2022\r\n"
        banner += f"rst:{low:#x} ({label}),boot:0xc (SPI_FAST_FLASH_BOOT)\r\n".encode()
        for port in (USB, UART):
            check(bytes(v for op, a, v, _ in self.bus if op == b"w" and a == port) == banner,
                  "watchdog banner")
        check(all(self.words[a] == word for a, word in PROFILE.items()) and
              not any(a in PROFILE for _, a, *_ in self.bus), "watchdog access")
        self.before_loader = False
        self.flash.active = True

    def verify(self):
        self.app.complete()
        check(self.transferred and self.arrived and self.app.entered and self.app.result == 34
              and self.app.primitive is None and self.stack.top-self.stack.low == 104,
              "missing refusal")
        check(self.loaded == self.reread == 11280 and self.words[CAUSE] == self.cause and
              all(self.words[a] == v for a, v in PROFILE.items()), "inherited state changed")
        reads, last = (24, RTC) if self.cause == 1 else (20, CAUSE)
        check(self.app.index == reads and self.app.expected[-1][1] == last and
              all(k == "r" for k, *_ in self.app.expected), "wrong refusal point")
        key = self.cause if self.cause in (1, 33) else self.cause & 31
        call, n, fingerprint = ROUTES[key]
        pcs = self.pcs
        check(len(pcs) == n and pcs[0] == RESET and pcs.index(CALL) == call and
              pcs.index(SRAM) == call+1 and pcs[-1] == SRAM+0xd0 and
              self.m.mem_read(pcs[-1], 2) == b"\x82\x80" and self.m.reg_read(PC) == SRAM+40
              and SRAM+40 not in pcs, "wrong route")
        check(sha256(pack(f"<{n}I", *pcs)).hexdigest() == fingerprint, "different instruction stream")

    def complete(self):
        self.run(250000)
        self.verify()
        return self


def banner(boot, port):
    return bytes(v for op, a, v, _ in boot.bus if op == b"w" and a == port)


def verify(rom, app):
    check(set(TRACE) == {9, 13, 16, 41, 45, 48}, "reset inventory")
    for fill in (0xa5, 0x5a):
        for cause in (1, 9, 13, 16):
            clear = Attempt(rom, app, fill, cause).complete()
            flagged = Attempt(rom, app, fill, cause | 32).complete()
            for port in (USB, UART):
                check(banner(clear, port) == banner(flagged, port), "flag changed console")
            check((clear.pcs == flagged.pcs) == (cause != 1), "unexpected flag branch")
            print(f"fill {fill:#x} cause {cause:#x}: {len(clear.pcs)}/{len(flagged.pcs)} hooks; "
                  f"{clear.app.index}/{flagged.app.index} reads; both park 34, no app MMIO writes")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
