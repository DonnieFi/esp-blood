"""Observe the saved SDK's RTC WDT requests at ROM entry; no ROM or silicon."""
import argparse
from io import BytesIO
from pathlib import Path
from struct import pack, unpack_from

from elftools.elf.elffile import ELFFile
from sdk_load import A0, END, PC, RA, RETURN, SDK_BIN, SDK_ELF, SP, SRAM, load_sdk
from firstlight_rv32 import check, rv, uc
from loader_reference import pinned

RTC, TG0 = (0, 0x600B1C00), (1, 0x60008000)
OPEN, LOCK, FLASHBOOT = 0x3A0, 0x3A4, 0x3B8
INIT, STAGE, ENABLE = 0x394, 0x39C, 0x3A8


def observe(sdk, source):
    m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
    m.mem_map(SRAM, END - SRAM)
    m.mem_write(SRAM, b"\xa5" * (END - SRAM))
    obj = ELFFile(BytesIO(pinned(sdk / "bootloader/bootloader.elf", SDK_ELF)))
    load_sdk(m, obj, pinned(sdk / "bootloader/bootloader.bin", SDK_BIN))
    entry, = obj.get_section_by_name(".symtab").get_symbol_by_name("bootloader_config_wdt")
    m.mem_map(0x40000000, 4096, uc.UC_PROT_EXEC | uc.UC_PROT_READ)
    m.mem_write(0x40000000, pack("<I", 0x8067) * 1024)
    transcript = []

    def rom(m, pc, size, _):
        # Record, never implement, these ROM calls. The SDK prepares its own contexts.
        op = pc - 0x40000000
        argc = {OPEN: 0, LOCK: 0, FLASHBOOT: 1, INIT: 3, STAGE: 3, ENABLE: 0}[op]
        a = m.reg_read(A0)
        check(SP - 32 <= a <= SP - 8 and not a % 4, "unexpected context")
        context = unpack_from("<II", m.mem_read(a, 8))
        args = tuple(m.reg_read(A0 + 1 + i) for i in range(argc))
        transcript.append((op, context, *args))
        m.reg_write(A0, 0)

    def read(m, offset, size, _):
        check(offset == 0x400 and size == 4, "unknown clock read")
        transcript.append(("source", source))
        return source

    def write(*args):
        raise RuntimeError("unexpected direct write")

    m.hook_add(uc.UC_HOOK_CODE, rom, None, 0x40000000, 0x40000FFF)
    m.mmio_map(0x600B0000, 4096, read, None, write, None)
    m.reg_write(rv.UC_RISCV_REG_SP, SP)
    m.reg_write(RA, RETURN)
    m.emu_start(entry["st_value"], RETURN, count=4000)
    check(m.reg_read(PC) == RETURN and m.reg_read(rv.UC_RISCV_REG_SP) == SP,
          "SDK did not return")
    expected = 9 * (136000 if source == 0 else 32768)
    check(transcript == [
        (OPEN, RTC), (FLASHBOOT, RTC, 0), (LOCK, RTC), (INIT, RTC, 0, 0, 0),
        ("source", source), (OPEN, RTC), (STAGE, RTC, 0, expected, 4),
        (ENABLE, RTC), (LOCK, RTC), (OPEN, TG0), (FLASHBOOT, TG0, 0), (LOCK, TG0),
    ], "unexpected SDK configuration request")
    print(f"RC selector {source}: SDK requests RTC stage 0, reset RTC, {expected} ticks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk_build", type=Path)
    args = parser.parse_args()
    for selector in range(4):
        observe(args.sdk_build, selector)
