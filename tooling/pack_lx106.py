"""Package the audited IRAM ELF for one specific ESP8266 flash profile. No port I/O."""
import hashlib
import io
import json
import struct
import sys
from functools import reduce
from operator import xor
from pathlib import Path

from elftools.elf.elffile import ELFFile
from probe_lx106 import require, run

DOCS = Path(__file__).resolve().parents[1] / "docs/esp8266"
FLASH = "pulse.flash.bin"
SECTOR = 4096


def describe(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def validate(image, ram, raw):
    header = struct.pack("<4B3I", 0xe9, 1, 2, 0x40, 0x40100040, 0x40100000, 340)
    # The v1 checksum does NOT protect the entry point or flash geometry.
    expected = header + raw + bytes(11) + bytes([reduce(xor, raw, 0xef)])
    require(len(image) == 368 and image == expected, "Wrong flash image")
    require(len(ram) == len(image) and ram[:4] == b"\xe9\x01\x00\x20"
            and ram[4:] == image[4:], "Not the M1 payload")
    return {
        "image": describe(image), "header_hex": header.hex(), "checksum": f"0x{image[-1]:02x}",
        "segment": describe(raw), "ram_image_changed_offsets": [2, 3],
        "flash_offset": 0, "flash_mode": "dio", "flash_mhz_header": 40,
        "flash_capacity": 4 * 1024 * 1024, "sector_zero": describe(image.ljust(SECTOR, b"\xff")),
        "erased_tail_bytes": SECTOR - len(image),
    }


def pack(folder):
    folder = folder.resolve()
    files = json.loads((DOCS / "payload.json").read_text())["files"]

    def audited(name):
        data = (folder / name).read_bytes()
        require(describe(data) == files[name], f"Not the audited {name}")
        return data

    elf = ELFFile(io.BytesIO(audited("pulse.elf")))
    ram = audited("pulse.ram.bin")
    segment, = (s for s in elf.iter_segments() if s["p_type"] == "PT_LOAD")
    require(elf["e_entry"] == 0x40100040 and segment["p_paddr"] == segment["p_vaddr"]
            == 0x40100000 and segment["p_filesz"] == segment["p_memsz"] == 340,
            "Unexpected load contract")
    require(run("esptool", "version").splitlines()[-1] == "5.7.0", "Need esptool 5.7.0")
    output = folder / "flash"
    output.mkdir()
    run("esptool", "--chip", "esp8266", "elf2image", "--version", "1",
        "--flash-mode", "dio", "--flash-size", "4MB", "--flash-freq", "40m",
        "--output", "flash-", folder / "pulse.elf", cwd=output)
    file, = output.iterdir()
    require(file.name == "flash-0x00000.bin", "Unexpected boot offset")
    ledger = validate(file.read_bytes(), ram, segment.data())
    file.rename(output / FLASH)
    (output / "flash.json").write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n")
    print(FLASH, ledger["image"])


if __name__ == "__main__":
    require(len(sys.argv) == 2, "usage: python3 tooling/pack_lx106.py M1_BUILD_DIRECTORY")
    pack(Path(sys.argv[1]))
