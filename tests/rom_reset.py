"""Execute the C6 reset vector through data/BSS initialization. No board I/O."""
import argparse
from pathlib import Path
from struct import iter_unpack

from c6_rom import BASE, TEXT, install, symbol
from firstlight_rv32 import END, SRAM, Rejected, check, rv, uc

CAUSE, STRAP = 0x600B0410, 0x60091038
MAIN, SP0 = 0x400188D0, 0x4087E610
PLIC = 0x20001000
MATRIX = tuple(range(0x6009004C, 0x60090064, 4))
PC, SP = rv.UC_RISCV_REG_PC, rv.UC_RISCV_REG_SP
CSR = [(0x40001708, 0, 0, 0), (0x40001710, 4, 0, 0),
       (0x4000173C, 0x800, 5, 1), (0x40001742, 0x801, 5, 1), (0x4000176E, 0, 6, 1)]


def initialize(m, elf, poison):
    """Populate ROM load addresses from the separate ELF data sections.

    Leave all destination bytes dirty. Only the CPU may perform the copies.
    """
    expected, sources, stores = bytearray(poison), set(), []
    used = set()
    for begin, end, form, prefix in (
            (0x40041EA8, 0x40042064, "<III", ".data"),
            (0x40042064, 0x40042184, "<II", ".bss")):
        by_addr = {sec["sh_addr"]: sec for sec in elf.iter_sections()
                   if sec.name.startswith(prefix) and sec["sh_size"] and SP0 <= sec["sh_addr"] < END}
        # This ELF has one allocated section for which the ROM has NO
        # clear record. Verify the exact gap and that its poison survives.
        if prefix == ".bss":
            spare = by_addr.pop(0x4087F318)
            check(spare.name == ".bss_slc" and spare["sh_type"] == "SHT_NOBITS"
                  and spare["sh_size"] == 332 and symbol(elf, "_bss_end_slc") == 0x4087F464,
                  "unexpected retained SLC range")
        records = list(iter_unpack(form, m.mem_read(begin, end - begin)))
        check(len(records) == (37 if prefix == ".data" else 36), "startup records")
        count = total = 0
        for lo, hi, *src in records:
            if lo == hi:
                continue
            n = hi - lo
            check(SP0 <= lo < hi <= END and lo % 4 == n % 4 == 0
                  and not used.intersection(range(lo, hi)), "initialization extent")
            used.update(range(lo, hi))
            sec = by_addr.pop(lo)
            check(sec["sh_size"] == n, "section extent")
            if src:
                address, = src
                check(TEXT[0] + TEXT[1] <= address < address + n <= 0x400425A0
                      and not sources.intersection(range(address, address+n))
                      and sec["sh_type"] == "SHT_PROGBITS", "ROM initializer")
                sources.update(range(address, address + n))
                value = sec.data()
                m.mem_write(address, value)
            else:
                value = bytes(n)
            expected[lo - SRAM:hi - SRAM] = value
            stores.extend((lo + i*4, v) for i, (v,) in enumerate(iter_unpack("<I", value)))
            total += n
            count += 1
        check(not by_addr and count == 18 and total == (1032 if prefix == ".data" else 4708),
              "unmatched SRAM section")
    # The other untouched interval is not a data/BSS section at all.
    check(symbol(elf, "_dram0_0_end") == 0x4087FAB0
          and symbol(elf, "_data_start_interface") == 0x4087FCE8, "interface gap")
    untouched = set(range(0x4087F318, 0x4087F464)) | set(range(0x4087FAB0, 0x4087FCE8))
    check(len(untouched) == 900 and used == set(range(SP0, END)) - untouched,
          "unexpected initialization gap")
    return expected, stores


class Reset:
    def __init__(self, rom, *, cause=1, strap=12, poison=0xA5):
        self.m = m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
        self.elf = install(m, rom)
        check(symbol(self.elf, "main") == MAIN and symbol(self.elf, "_start") == BASE, "ROM entry")
        m.mem_map(SRAM, END - SRAM, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        dirty = bytes([poison]) * (END - SRAM)
        m.mem_write(SRAM, dirty)
        self.expected, self.stores = initialize(m, self.elf, dirty)
        self.before_main = True
        self.count, self.custom = 0, []
        self.io = [("r", CAUSE, cause), ("r", STRAP, strap)]
        if strap & 8:
            for i, addr in enumerate(MATRIX):
                word = 0x1800 | ((i % 2) << 8)
                self.io.extend([("r", addr, word), ("w", addr, word & ~256)])
        self.io += [("w", PLIC + offset, value) for offset, value in
                    ((0x3FC, 1), (0x7FC, 1), (0, 0), (0x90, 1))]
        for page in (PLIC, CAUSE & ~4095, STRAP & ~4095, MATRIX[0] & ~4095):
            m.mmio_map(page, 4096, self.read, page, self.write, page)
        m.hook_add(uc.UC_HOOK_INTR, self.exception)
        m.hook_add(uc.UC_HOOK_MEM_WRITE | uc.UC_HOOK_MEM_READ, self.memory, None, SRAM, END-1)
        m.reg_write(SP, 0xFFFF0000)
        m.reg_write(rv.UC_RISCV_REG_MIE, 0x888)

    def exception(self, m, number, _):
        # Unicorn 2.1.4 already advanced PC by four. Model only the five
        # known, write-only CSR requests; never write PC, branch or data.
        check(self.before_main and number == 2 and len(self.custom) < len(CSR), "unexpected interrupt")
        pc, csr, src, value = CSR[len(self.custom)]
        word = int.from_bytes(m.mem_read(pc, 4), "little")
        check(m.reg_read(PC) == pc + 4 and word == (csr << 20 | src << 15 | 0x1073)
              and m.reg_read(rv.UC_RISCV_REG_X0 + src) == value, "unexpected CSR")
        self.custom.append((csr, value))

    def memory(self, m, kind, addr, size, value, arg):
        if self.before_main:
            check(kind == uc.UC_MEM_WRITE and size == 4 and self.count < len(self.stores)
                  and (addr, value) == self.stores[self.count], "unexpected SRAM access")
            self.count += 1

    def read(self, m, offset, size, page):
        op, addr, value = self.io.pop(0)
        check(op == "r" and addr == page + offset and size == 4, "unexpected reset read")
        return value

    def write(self, m, offset, size, value, page):
        check(size == 4 and self.io.pop(0) == ("w", page + offset, value), "unexpected reset write")

    def at_main(self):
        m = self.m
        check(self.before_main and m.reg_read(PC) == MAIN and m.reg_read(SP) == SP0
              and not m.reg_read(rv.UC_RISCV_REG_GP) and not m.reg_read(rv.UC_RISCV_REG_MIE)
              and m.reg_read(rv.UC_RISCV_REG_MSTATUS) == 8
              and m.reg_read(rv.UC_RISCV_REG_MTVEC) == 0x40001501, "ROM main CPU state")
        check(not self.io and len(self.custom) == 5 and self.count == len(self.stores) == 1435,
              "incomplete reset")
        check(m.mem_read(SRAM, END - SRAM) == self.expected, "unexpected reset SRAM")
        self.before_main = False


def verify(rom):
    for cause in (1, 16):
        for strap in (4, 8, 12):
            for poison in (0xA5, 0x5A):
                r = Reset(rom, cause=cause, strap=strap, poison=poison)
                r.m.emu_start(BASE, MAIN, count=20000, timeout=2000000)
                check(not r.m.query(uc.UC_QUERY_TIMEOUT), "reset timeout")
                r.at_main()
    for addr in (SRAM, SP0 - 1, SP0, SP0 + 4, 0x4087F318, 0x4087F463,
                 0x4087FAB0, 0x4087FCE7, 0x4087FFF8, END - 1):
        r = Reset(rom)
        r.m.emu_start(BASE, MAIN, count=20000, timeout=2000000)
        r.m.mem_write(addr, bytes([r.m.mem_read(addr, 1)[0] ^ 1]))
        try:
            r.at_main()
        except Rejected as exc:
            check(str(exc) == "unexpected reset SRAM", "wrong control")
        else:
            raise AssertionError("missed SRAM fault")
    print("12 reset prefixes, each 1,435 stores; 1,032 copied, 4,708 cleared bytes."
          " Ten host SRAM controls rejected. ROM main not yet executed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rom", type=Path)
    verify(parser.parse_args().rom)
