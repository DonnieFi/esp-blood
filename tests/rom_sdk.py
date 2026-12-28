"""Pinned C6 ROM reset to the first call of the real, three-segment SDK loader."""
import argparse
from io import BytesIO
from pathlib import Path
from struct import pack, unpack_from

import esptool
from c6_rom import BASE
from elftools.elf.elffile import ELFFile
from esptool.bin_image import ESP32C6FirmwareImage
from firstlight_rv32 import END, SRAM, check, rv, uc
from loader_reference import pinned
from rom_flash import Flash
from rom_load import CALL
from rom_main import FLASH, PC, RA, RTC, SP, SP0, TG0, TG1, UART, USB, Main
from sdk_init import BSS, BSS_SIZE, ENTRY
from sdk_load import SDK_BIN, SDK_ELF
from sdk_load import SP as SYNTHETIC

INIT = 0x4086B99C
TOP = 0x4087E450
# Address, first byte in the packed image, size after padding, ELF flags.
LAYOUT = (
    (0x40875730, 0x20, 5844, 6),
    (0x4086B910, 0x16FC, 3240, 5),
    (0x4086E610, 0x23AC, 12888, 5),
)
BUS = "cfcf772b2a514420eed6bf7225ca3e3088557391e83b14dc58fd20f861a5c397"
ORDER = "903aa1e0646898070656fa99a2bc8cdcf96a99c14b2871d63d1a8962570358cf"


def reference(root):
    """No host installation of SDK segments, BSS or stack."""
    check(esptool.__version__ == "5.7.0", "esptool version")
    raw = pinned(root / "bootloader/bootloader.bin", SDK_BIN)
    elf = ELFFile(BytesIO(pinned(root / "bootloader/bootloader.elf", SDK_ELF)))
    image = ESP32C6FirmwareImage(BytesIO(raw))
    check(elf.little_endian and elf.elfclass == 32 and elf["e_machine"] == "EM_RISCV"
          and elf["e_entry"] == image.entrypoint == ENTRY and len(raw) == 22064, "wrong target")
    check(image.checksum == image.calculate_checksum() and image.stored_digest == image.calc_digest
          and image.stored_digest == raw[-32:], "invalid SDK image")
    bss = elf.get_section_by_name(".dram0.bss")
    check(bss["sh_type"] == "SHT_NOBITS" and bss["sh_addr"] == BSS
          and bss["sh_size"] == BSS_SIZE, "BSS extent")
    loads = list(elf.iter_segments(type="PT_LOAD"))
    for seg, (addr, pos, n, flags) in zip(image.segments, LAYOUT, strict=True):
        source, = (p for p in loads if 0 <= addr - p["p_vaddr"] < p["p_filesz"])
        loads.remove(source)
        data = source.data()[addr-source["p_vaddr"]:]
        check(source["p_flags"] == flags and (seg.addr, len(seg.data)) == (addr, n)
              and unpack_from("<II", raw, pos-8) == (addr, n)
              and raw[pos:pos+n] == seg.data == data + bytes(-len(data) % 4), "segment mismatch")
    check(not loads, "unexplained program header")
    return raw


def expected():
    def reads(lo, hi, pc=0x40030D18):
        return [(i, 4, pc) for i in range(lo, hi, 4)]

    flash = reads(0, 24) * 2
    ram = []
    cursor = 24
    for addr, pos, size, _ in LAYOUT:
        check(pos == cursor + 8, "noncontiguous input")
        flash += reads(cursor, pos) + reads(pos, pos+size, 0x4001B0BA)
        ram.extend((addr+i, pos+i) for i in range(0, size, 4))
        cursor = pos + size
    flash.append((0x560F, 1, 0x4001AE6C))
    flash += reads(cursor, 0x5610) + reads(0x5610, 0x5630, 0x40030C38)
    return flash, ram


class SecondStage(Main):
    def __init__(self, rom, root, fill):
        super().__init__(rom, poison=fill)
        self.fill = fill
        self.raw = reference(root)
        self.sources, self.destinations = expected()
        self.flash = Flash(self.m, self.raw, self.words, None)
        self.loaded = self.reread = 0
        self.low = SP0
        self.frames, self.blocks = [], []
        self.called = self.in_init = False
        self.m.hook_add(uc.UC_HOOK_CODE, self.select, None, FLASH, FLASH)
        self.m.hook_add(uc.UC_HOOK_CODE, self.transfer, None, CALL, CALL)
        self.m.hook_add(uc.UC_HOOK_BLOCK, self.stage, None, SRAM, END-1)

    def select(self, *args):
        self.selected()
        n = 0x4087C610 - SRAM
        check(self.m.mem_read(SRAM, n) == bytes([self.fill]) * n, "unexpected preload")
        self.flash.active = True

    def read(self, m, offset, size, page):
        if self.before_loader:
            return super().read(m, offset, size, page)
        return self.flash.read(m, page+offset, size)

    def write(self, m, offset, size, value, page):
        if self.before_loader:
            return super().write(m, offset, size, value, page)
        self.flash.write(m, page+offset, size, value)

    def memory(self, m, kind, addr, size, value, arg):
        if self.before_loader:
            return super().memory(m, kind, addr, size, value, arg)
        pc = m.reg_read(PC)
        if self.called:
            check(kind == uc.UC_MEM_WRITE, "unexpected prologue read")
            self.frames.append((pc, addr, size, value))
        elif addr >= 0x4087C610:
            check(addr + size <= END, "workspace extent")
            self.low = min(self.low, addr)
            for a in range(addr, addr+size):
                if kind == uc.UC_MEM_WRITE:
                    self.written.add(a)
                elif a < SP0 or 0x4087F318 <= a < 0x4087F464 or 0x4087FAB0 <= a < 0x4087FCE8:
                    check(a in self.written, "dirty workspace")
        elif kind == uc.UC_MEM_WRITE:
            target, source = self.destinations[self.loaded]
            check(addr == target and size == 4 and pc == 0x4001B0C2
                  and self.flash.reads[-1] == (source, 4, 0x4001B0BA)
                  and value == unpack_from("<I", self.raw, source)[0], "wrong copy")
            self.flash.record(b"w", addr, size, value, pc)
            self.loaded += 1
        else:
            check(self.reread < self.loaded and size == 4, "read before copy")
            target, source = self.destinations[self.reread]
            word = m.mem_read(addr, size)
            check(addr == target and word == self.raw[source:source+4], "wrong readback")
            self.flash.record(b"r", addr, size, int.from_bytes(word, "little"), pc)
            self.reread += 1

    def transfer(self, m, pc, size, arg):
        check(not self.before_loader and not self.called and size == 2
              and m.reg_read(rv.UC_RISCV_REG_A5) == ENTRY and m.reg_read(SP) == TOP, "SDK target")
        check(self.flash.reads == self.sources and self.loaded == self.reread == 5493
              and len(self.destinations) == self.loaded and self.low == 0x4087E310, "SDK copy extent")
        check(self.flash.count == 25375 and self.flash.trace.hexdigest() == ORDER
              and self.flash.complete() == BUS and self.delays == [0x400175F0, 0x40017600],
              "ROM event order")
        log = "SPIWP:0xee\r\nmode:DIO, clock div:2\r\n"
        for addr, pos, n, flags in LAYOUT:
            check(m.mem_read(addr, n) == self.raw[pos:pos+n], "RAM contents")
            log += f"load:{addr:#x},len:{n:#x}\r\n"
            if flags == 5:
                page = addr & ~4095
                m.mem_protect(page, ((addr+n+4095) & ~4095) - page,
                              uc.UC_PROT_EXEC | uc.UC_PROT_READ)
        log += f"entry {ENTRY:#x}\r\n"
        for port in (UART, USB):
            out = bytes(v for op, a, v, _ in self.flash.bus if op == b"w" and a == port)
            check(out == log.encode(), "ROM output")
        check(self.words[RTC] == 0x13214 and self.words[RTC+4] == 200000
              and self.words[TG0] == self.words[TG1] == 0x4C000, "watchdog changed")
        self.called = True

    def stage(self, m, pc, size, arg):
        check(self.called and any(flags == 5 and a <= pc < pc+size <= a+n
                                  for a, _, n, flags in LAYOUT), "wrong SDK execution range")
        self.blocks.append(pc)
        if pc == ENTRY:
            check(self.blocks == [ENTRY] and m.reg_read(SP) == TOP and m.reg_read(RA) == CALL + 2
                  and m.reg_read(rv.UC_RISCV_REG_GP) == 0 and m.reg_read(rv.UC_RISCV_REG_MIE) == 0
                  and m.reg_read(rv.UC_RISCV_REG_MSTATUS) == 8
                  and m.reg_read(rv.UC_RISCV_REG_MTVEC) == 0x40001501, "SDK entry state")
        elif pc == INIT:
            check(self.blocks == [ENTRY, 0x4086B92C, INIT] and m.reg_read(SP) == TOP-192
                  and m.reg_read(RA) == 0x4086B92E and self.frames == [(ENTRY+2, TOP-4, 4, CALL+2)]
                  and m.mem_read(TOP-4, 4) == pack("<I", CALL+2), "wrong caller frame")
            check(m.mem_read(BSS, BSS_SIZE) == bytes([self.fill]) * BSS_SIZE, "BSS preloaded")
            self.in_init = True
            self.at_init(m)

    def at_init(self, m):
        m.emu_stop()

    def run(self):
        self.m.emu_start(BASE, 0, count=2_000_000, timeout=8_000_000)
        check(self.in_init and not self.m.query(uc.UC_QUERY_TIMEOUT), "no SDK call or host timeout")


def verify(rom, root):
    for fill in (0xA5, 0x5A):
        cpu = SecondStage(rom, root, fill)
        cpu.run()
        check(cpu.m.reg_read(PC) == INIT, "expected init entry")
        print(f"fill {fill:#x}: {len(cpu.sources)} reads, {cpu.loaded} words copied;"
              f" {BSS_SIZE} B still dirty, SP {TOP:#x} -> {TOP-192:#x}")
    print(f"ROM supplied SP differs from earlier model by {TOP-SYNTHETIC} bytes. Not hardware.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rom", type=Path)
    parser.add_argument("sdk", type=Path)
    args = parser.parse_args()
    verify(args.rom, args.sdk)
