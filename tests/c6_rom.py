"""Map only two pinned, immutable regions of a locally supplied Espressif C6 ROM ELF."""
from io import BytesIO

from elftools.elf.elffile import ELFFile
from firstlight_rv32 import check, uc
from loader_reference import pinned

SHA = "788e1d38724aeb8fd974fa10c4a7b089c02627d35342ce84b9e0b12b239f3551"
BASE = 0x40000000
TEXT = (BASE, 0x42196, 5)
DATA = (0x40048400, 0x5FA8, 4)


def install(m, path):
    elf = ELFFile(BytesIO(pinned(path, SHA)))
    check(elf["e_entry"] == BASE and elf.elfclass == 32 and elf.little_endian
          and elf["e_machine"] == "EM_RISCV", "expected ESP32-C6 rev0 ROM")
    loads = [s for s in elf.iter_segments(type="PT_LOAD") if BASE <= s["p_vaddr"] < 0x40050000
             and s["p_memsz"]]
    check(len(loads) == 2, "ROM load count")
    for segment, (addr, length, flags) in zip(loads, (TEXT, DATA), strict=True):
        check(segment["p_vaddr"] == segment["p_paddr"] == addr
              and segment["p_memsz"] == segment["p_filesz"] == length
              and segment["p_flags"] == flags, "ROM layout")
        page, end = addr & ~4095, (addr + length + 4095) & ~4095
        m.mem_map(page, end - page, uc.UC_PROT_READ | (uc.UC_PROT_EXEC if flags & 1 else 0))
        m.mem_write(addr, segment.data())
        check(m.mem_read(addr, length) == segment.data(), "ROM bytes")
    # Never map the ELF's extra flash region or its zero-fill SRAM as ROM.
    return elf


def symbol(elf, name):
    item, = elf.get_section_by_name(".symtab").get_symbol_by_name(name)
    return item["st_value"]
