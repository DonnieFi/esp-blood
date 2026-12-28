"""Encode and independently inspect the two mapped SRAM ranges in memory only."""
import sys
from functools import reduce
from hashlib import sha256
from io import BytesIO
from operator import xor
from pathlib import Path

import esptool
from esptool.bin_image import ELFSection, ESP32C6FirmwareImage
from firstlight_rv32 import Rejected, check
from flight_contract import BASE, HEADER, Inputs

SPLIT, END, TAIL = 816, 25996, 26000
SHA = "9320964865599467f7efe87cbbdc7a6f73325a66425d188bff3c4218642681ec"


def encode(pair):
    check(esptool.__version__ == "5.7.0", "need esptool 5.7.0")
    image = ESP32C6FirmwareImage()
    image.entrypoint, image.flash_mode, image.flash_size_freq, image.max_rev_full = BASE, 2, 32, 99
    image.segments = [ELFSection(b".text", BASE, pair.text, 6),
                      ELFSection(b".rodata", HEADER, pair.block, 2)]
    raw = image.save(None)
    parsed = ESP32C6FirmwareImage(BytesIO(raw))
    check(parsed.entrypoint == BASE and parsed.calc_digest == parsed.stored_digest
          and parsed.checksum == parsed.calculate_checksum()
          and [(s.addr, s.data) for s in parsed.segments] ==
          [(BASE, pair.text+bytes(2)), (HEADER, pair.block)], "esptool readback")
    return raw


def inspect(pair, data):
    check(len(data) == 26032, "length")
    check(data[:24] == bytes.fromhex("e902022000008640ee0000000d0000000063000000000001"), "header")
    check(data[24:32] == bytes.fromhex("0000864010030000"), "first range")
    check(data[32:814] == pair.text, "Flight")
    check(data[814:816] == bytes(2), "Flight fill")
    check(data[816:824] == bytes.fromhex("0010864054620000"), "second range")
    check(data[824:872] == pair.header, "descriptor")
    check(data[872:25980] == pair.app.text, "Duet")
    check(data[25980:25994] == pair.app.ro, "constants")
    check(data[25994:25996] == bytes(2), "Duet fill")
    check(data[25996:25999] == bytes(3), "tail")
    check(data[25999] == reduce(xor, pair.text+pair.block, 0xef), "checksum")
    check(data[26000:] == sha256(data[:26000]).digest(), "digest")
    check(sha256(data).hexdigest() == SHA, "fixture")
    return ((BASE, 32, data[32:SPLIT]), (HEADER, 824, data[824:END]))


def seal(pair):
    raw = encode(pair)
    check(raw == encode(pair), "unstable encoding")
    return raw, inspect(pair, raw)


def exercise(pair):
    raw, _ = seal(pair)

    def reject(data, reason):
        try:
            inspect(pair, data)
        except Rejected as exc:
            check(str(exc) == reason, "wrong rejection")
        else:
            raise AssertionError("accepted changed " + reason)

    reject(raw[:-1], "length")
    reject(raw+bytes(1), "length")
    changed = bytearray(raw)
    start = 0
    for end, reason in ((24, "header"), (32, "first range"), (814, "Flight"), (816, "Flight fill"),
                        (824, "second range"), (872, "descriptor"), (25980, "Duet"),
                        (25994, "constants"), (25996, "Duet fill"), (25999, "tail"),
                        (26000, "checksum"), (26032, "digest")):
        for i in range(start, end):
            changed[i] ^= 1 << (i % 8)
            reject(changed, reason)
            changed[i] = raw[i]
        start = end
    check(start == len(raw) and changed == raw, "incomplete sweep")
    print(start, "one-bit changes and two length changes rejected by independent host reader")


if __name__ == "__main__":
    exercise(Inputs(Path(sys.argv[1]), Path(sys.argv[2])))
