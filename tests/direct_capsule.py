"""In-memory C6 single-segment experiment. No file output, serial access or deployment."""
from io import BytesIO
from types import SimpleNamespace

import esptool
from esptool.bin_image import ELFSection, ESP32C6FirmwareImage

from firstlight_rv32 import Image, SRAM, check, uc
from ram_format import inspect


def packed(text):
    """Use Espressif's serializer and reparse its output before the independent check."""
    check(esptool.__version__ == "5.7.0", "need esptool 5.7.0")
    obj = ESP32C6FirmwareImage()
    obj.entrypoint = SRAM
    obj.flash_mode, obj.flash_size_freq = 2, 0x20
    obj.max_rev_full = 99
    obj.segments = [ELFSection(b".text", SRAM, text, 6)]
    raw = obj.save(None)
    parsed = ESP32C6FirmwareImage(BytesIO(raw))
    seg, = parsed.segments
    check(parsed.entrypoint == seg.addr == SRAM and parsed.checksum == parsed.calculate_checksum()
          and parsed.stored_digest == parsed.calc_digest and seg.data == text + bytes(-len(text) % 4),
          "esptool round trip")
    return raw


def load(elf, identity):
    """Only the approved ELF's symbols, never its load records, go to the CPU."""
    ref = Image(elf)
    check(ref.sha == identity, "unreviewed ELF")
    code, stack = ref.loads
    text = code[3]
    check(code[:3] == (SRAM, len(text), uc.UC_PROT_READ | uc.UC_PROT_EXEC)
          and stack == (SRAM + 0xC000, 0x4000, uc.UC_PROT_READ | uc.UC_PROT_WRITE, b"")
          and ref.stack_top == SRAM + 0x10000 and ref.entry == SRAM, "unexpected SRAM layout")
    raw = packed(text)
    entry, target, data = inspect(raw, text)
    check(raw == packed(text), "unstable serialization")
    runtime = SimpleNamespace(
        entry=entry, sym=ref.sym, stack_top=SRAM + 0x10000,
        code=[(target, target + len(text))],
        loads=[(target, len(data), uc.UC_PROT_READ | uc.UC_PROT_EXEC, data),
               (SRAM + 0xC000, 0x4000, uc.UC_PROT_READ | uc.UC_PROT_WRITE, b"")])
    return runtime, raw, text
