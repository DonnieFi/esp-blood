"""One uninterrupted RV32 run from C6 ROM reset to a standalone Blood refusal."""
import argparse
from pathlib import Path
from struct import unpack_from

from c6_rom import BASE
from direct_arrival import SHA, Stack
from direct_capsule import load
from direct_owned import ELF
from firstlight_rv32 import END, SRAM, check, rv, uc
from rom_flash import CMD, FREEZE, RDID, RDSR, SYNC, WAKE, WRDI, Flash
from rom_main import FLASH, PC, PLIC, RA, RTC, SP, SP0, TG0, TG1, UART, USB, Main
from supervised_clock import COLD, GATES, TIMER
from supervised_cpu import QUIET, Trace

CALL = 0x4001B1BE
BUS = {
    SHA: "bdb1c6fe20399a8a7b94aece2ebceae2aac3a2151dd4482768af03899679803f",
    ELF: "a02d5b3ad30c7e8ab60e47e0a3d884526230633e46f00c155c9faba949a0921c",
}
# Also bind cross-device event order, not just the control-register stream.
ORDER = {
    SHA: (3260, "91f1b51f694deaf5a2a75303c2e6ee2f268bad48f7aa998fc436ef1c56e3dfc7"),
    ELF: (13720, "e6816cbb321a8fadbeae81d23a207db5f79fa20f8d8ba39969deb494e98b40b6"),
}
# Control input, polling address, value, load PC and number of flash reads.
STALLS = [
    (WAKE, CMD, WAKE, 0x400242E2, 0), (WRDI, CMD, WRDI, 0x400242AA, 0),
    (RDID, CMD, RDID, 0x40024B62, 2), (RDSR, CMD, RDSR, 0x4002427A, 6),
    (FREEZE, FREEZE, 1 << 16, 0x4002781E, 0), (SYNC, SYNC, 1, 0x400276EC, 0),
]
# Favorable inputs not already covered by the ROM reset model. Never
# replace a value established by ROM main, including its watchdog words.
SAMPLES = {
    PLIC+12: 0, 0x60010134: 0, 0x60010138: 0, 0x6001013C: 0,
    0x600B019C: 0xFFFFFFFF, 0x600B0198: 0xFFFFFFFF, 0x60096054: 1,
    0x60096058: 1 << 22, 0x600B0404: 0x7FF, 0x600B040C: 0, 0x600B0400: 4,
    0x6000A064: 0, 0x6000A068: 0, 0x600B0C10: 0, 0x6000A004: 0,
    TIMER: 0x46000000, 0x600B0980: 0, 0x600B1C18: 0,
}
EXPECT = {
    SHA: (16, QUIET + GATES + [("r", TIMER, COLD)]),
    ELF: (34, QUIET + GATES + [
        ("r", 0x600B0404, 0x7FF), ("r", 0x600B040C, 0), ("r", 0x600B0410, 1),
        ("r", 0x600B0980, 0), ("r", 0x600B0834, 0), ("r", 0x600B1C18, 0),
        ("r", RTC, 0x13214),
    ]),
}


def flash_reads(n):
    def words(lo, hi, pc=0x40030D18):
        return [(off, 4, pc) for off in range(lo, hi, 4)]

    end = 32 + n
    return (words(0, 24) + words(0, 32) + words(32, end, 0x4001B0BA)
            + [(end+15, 1, 0x4001AE6C)] + words(end, end+16)
            + words(end+16, end+48, 0x40030C38))


class Application(Trace):
    """Attach only observation hooks. No new core, stack, PC or application bytes."""
    def __init__(self, m, image, identity):
        self.m, self.image = m, image
        self.code, self.expected = EXPECT[identity]
        self.index = 0
        self.primitive = self.result = None
        self.entered = False
        for key in ("esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
            addr = image.sym[key]
            m.hook_add(uc.UC_HOOK_CODE, self.boundary, key, addr, addr)

    def sample(self, addr, size, word):
        check(self.access("r", addr, size) == word, f"unexpected inherited state {addr:#x}")
        return word

    def complete(self):
        check(self.result == self.code and self.index == len(self.expected)
              and self.m.reg_read(PC) == self.image.sym["park"], "wrong park or trace")


class AppStack(Stack):
    def __init__(self, m, top):
        self.live = False
        super().__init__(m, top)

    def access(self, *args):
        if self.live:
            super().access(*args)


class Boot(Main):
    def __init__(self, rom, elf, identity, poison, stuck=None):
        super().__init__(rom, poison=poison)
        image, raw, self.text = load(elf, identity)
        self.data = image.loads[0][3]
        self.identity = identity
        self.issued = self.last_poll = 0
        self.loaded = self.reread = 0
        self.low = SP0
        self.transferred = self.arrived = False
        m = self.m
        self.app = Application(m, image, identity)
        self.stack = AppStack(m, image.stack_top)
        self.flash = Flash(m, raw, self.words, stuck)
        for addr, word in SAMPLES.items():
            self.words.setdefault(addr, word)
        m.mmio_map(TIMER, 4096, self.read, TIMER, self.write, TIMER)
        m.hook_add(uc.UC_HOOK_CODE, lambda *_: self.selected(), None, FLASH, FLASH)
        m.hook_add(uc.UC_HOOK_CODE, self.transfer, None, CALL, CALL)
        m.hook_add(uc.UC_HOOK_BLOCK, self.application, None, SRAM, END-1)
        if stuck is not None:
            m.hook_add(uc.UC_HOOK_CODE, self.issued_one)

    def issued_one(self, *args):
        self.issued += 1

    def selected(self):
        super().selected()
        self.flash.active = True

    def rom_block(self, *args):
        check(not self.arrived, "unexpected return to ROM")
        Main.rom_block(*args)

    def rom_read(self, *args):
        check(not self.arrived, "unexpected app ROM data access")
        Main.rom_read(*args)

    def memory(self, m, kind, addr, size, value, arg):
        if self.before_loader:
            return super().memory(m, kind, addr, size, value, arg)
        if self.arrived:
            return  # AppStack enforces the only data window now.
        if addr < SRAM + len(self.data):
            offset = addr - SRAM
            check(size == 4 and offset + size <= len(self.data), "copy extent")
            if kind == uc.UC_MEM_WRITE:
                check(m.reg_read(PC) == 0x4001B0C2 and self.loaded == offset
                      and self.flash.reads[-1] == (32+offset, 4, 0x4001B0BA)
                      and value == unpack_from("<I", self.data, offset)[0], "copy mismatch")
                self.flash.record(b"w", addr, size, value, m.reg_read(PC))
                self.loaded += size
            else:
                check(self.reread == offset and self.loaded >= offset + size, "unloaded read")
                word = int.from_bytes(m.mem_read(addr, size), "little")
                self.flash.record(b"r", addr, size, word, m.reg_read(PC))
                self.reread += size
            return
        check(0x4087C610 <= addr < addr + size <= END, "outside ROM workspace")
        self.low = min(self.low, addr)
        for a in range(addr, addr + size):
            if kind == uc.UC_MEM_WRITE:
                self.written.add(a)
            elif a < SP0 or 0x4087F318 <= a < 0x4087F464 or 0x4087FAB0 <= a < 0x4087FCE8:
                check(a in self.written, "dirty ROM read")

    def read(self, m, offset, size, page):
        if self.before_loader:
            return super().read(m, offset, size, page)
        addr = page + offset
        if self.arrived:
            return self.app.sample(addr, size, self.words[addr])
        self.last_poll = self.issued
        return self.flash.read(m, addr, size)

    def write(self, m, offset, size, value, page):
        if self.before_loader:
            return super().write(m, offset, size, value, page)
        check(not self.arrived, "write after handoff")
        self.flash.write(m, page + offset, size, value)

    def transfer(self, m, pc, size, arg):
        n = len(self.data)
        check(not self.before_loader and not self.transferred and size == 2
              and m.reg_read(rv.UC_RISCV_REG_A5) == SRAM, "wrong ROM jump")
        check(self.flash.reads == flash_reads(n) and self.loaded == self.reread == n
              and m.mem_read(SRAM, n) == self.data and self.low == 0x4087E310, "bad SRAM image")
        check((self.flash.count, self.flash.trace.hexdigest()) == ORDER[self.identity],
              "loader event interleaving")
        check(self.flash.complete() == BUS[self.identity]
              and self.delays == [0x400175F0, 0x40017600], "loader event drift")
        log = f"SPIWP:0xee\r\nmode:DIO, clock div:2\r\nload:{SRAM:#x},len:{n:#x}\r\nentry {SRAM:#x}\r\n"
        for port in (UART, USB):
            out = bytes(v for op, a, v, _ in self.flash.bus if op == b"w" and a == port)
            check(out == log.encode(), "loader output")
        check(self.words[RTC] == 0x13214 and self.words[RTC+4] == 200000
              and self.words[TG0] == self.words[TG1] == 0x4C000, "watchdog changed")
        # Emulator guard only. Do not emulate jalr or write registers here.
        m.mem_protect(SRAM, (n + 4095) & ~4095, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        self.transferred = True

    def application(self, m, pc, size, arg):
        check(self.transferred and SRAM <= pc < pc + size <= SRAM + len(self.text),
              "execution outside copied instructions")
        if not self.arrived:
            check(pc == SRAM and m.reg_read(RA) == CALL + 2 and m.reg_read(SP) == 0x4087E450
                  and m.reg_read(rv.UC_RISCV_REG_GP) == 0, "wrong inherited registers")
            check(m.reg_read(rv.UC_RISCV_REG_MSTATUS) == 8 and m.reg_read(rv.UC_RISCV_REG_MIE) == 0
                  and m.reg_read(rv.UC_RISCV_REG_MTVEC) == 0x40001501, "wrong inherited CSRs")
            self.arrived = self.stack.live = True

    def run(self, budget):
        self.m.emu_start(BASE, 0, count=budget, timeout=6_000_000)
        check(not self.m.query(uc.UC_QUERY_TIMEOUT), "host timeout")


def verify(rom, arrival, owned):
    for elf, identity in ((arrival, SHA), (owned, ELF)):
        for fill in (0xA5, 0x5A):
            boot = Boot(rom, elf, identity, fill)
            boot.run(1_000_000)
            check(boot.arrived and boot.stack.written, "no application stack")
            boot.app.complete()
            print(f"fill {fill:#x}: {len(boot.flash.reads)} flash reads, {boot.loaded} B copied,"
                  f" {boot.stack.top-boot.stack.low} B stack, {boot.app.index} app reads,"
                  f" no app MMIO writes, park {boot.app.result}")
    for stuck, addr, value, pc, count in STALLS:
        boot = Boot(rom, arrival, SHA, 0xA5, stuck)
        boot.run(107_000)
        check(not (boot.before_loader or boot.transferred or boot.loaded or boot.app.entered)
              and not boot.flash.digest.message and boot.issued == 107_000
              and 0 <= boot.issued - boot.last_poll <= 3
              and boot.m.reg_read(PC) == (pc + 2 if stuck == FREEZE else pc)
              and boot.flash.reads == flash_reads(len(boot.data))[:count]
              and boot.flash.bus[-512:] == [(b"r", addr, value, pc)] * 512, "poll escaped")
    print(f"{len(STALLS)} bounded ROM polling controls. Not elapsed time. Hardware NO-GO.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rom", "arrival", "owned"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    verify(args.rom, args.arrival, args.owned)
