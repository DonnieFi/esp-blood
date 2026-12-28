"""Offline First Light format exercise. No serial access or file output."""
from hashlib import sha256
from io import BytesIO
from struct import pack

import esptool
from elftools.elf.elffile import ELFFile
from esptool.bin_image import ELFSection, ESP32C6FirmwareImage


def frame(elf_bytes):
    """Wrap just the executable load, never the NOLOAD stack, in RAM."""
    if esptool.__version__ != "5.7.0":
        raise ValueError("need esptool 5.7.0")
    elf = ELFFile(BytesIO(elf_bytes))
    loads = list(elf.iter_segments(type="PT_LOAD"))
    if (elf.elfclass != 32 or not elf.little_endian or elf["e_machine"] != "EM_RISCV"
            or elf["e_type"] != "ET_EXEC" or elf["e_entry"] != 0x40800000 or len(loads) != 2):
        raise ValueError("not a First Light SRAM ELF")
    rx, stack = loads
    if (rx["p_paddr"] != rx["p_vaddr"] or rx["p_vaddr"] != elf["e_entry"]
            or rx["p_flags"] != 5 or rx["p_filesz"] != rx["p_memsz"]
            or not 0 < rx["p_filesz"] <= 0xC000 or rx["p_filesz"] % 2
            or stack["p_paddr"] != 0x4080C000 or stack["p_vaddr"] != 0x4080C000
            or stack["p_flags"] != 6 or stack["p_filesz"] or stack["p_memsz"] != 16384):
        raise ValueError("unexpected SRAM contract")
    data = rx.data()
    if len(data) != rx["p_filesz"] or elf.get_section_by_name(".text").data() != data:
        raise ValueError("unexpected text segment")
    # esp_app_desc_t v5.5.7. No simulated date or claim to be an IDF app.
    desc = pack("<4I32s32s16s16s32s32sHHB75x", 0xABCD5432, 0, 0, 0,
                b"offline", b"firstlight", b"", b"", b"blood-0.0.25",
                sha256(elf_bytes).digest(), 0, 99, 16)
    image = ESP32C6FirmwareImage()
    image.entrypoint = elf["e_entry"]
    image.flash_mode = 2
    image.flash_size_freq = 0x20  # C6 encoding for the 4 MiB DIO / 80 MHz profile
    image.max_rev_full = 99
    # The C6 loader requires two shared I/D mappings. Both are data.
    # esptool interleaves the RX load and a zero-address alignment segment.
    image.segments = [
        ELFSection(b".flash.appdesc", 0x42000020, desc, 2),
        ELFSection(b".text", image.entrypoint, data, 6),
        ELFSection(b".identity", 0x42010020, sha256(data).digest(), 2),
    ]
    return image.save(None)
