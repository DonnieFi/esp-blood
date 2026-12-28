"""Two-segment C6 framing, for the offline station only. All bytes stay in RAM."""
from dataclasses import dataclass
from functools import reduce
from hashlib import sha256
from io import BytesIO
from operator import xor
from pathlib import Path
from struct import pack
import sys

from esptool.bin_image import ELFSection, ESP32C6FirmwareImage

from air_rv32 import BASE, RO
from firstlight_rv32 import Rejected, check
from lease_contract import LeaseImage


@dataclass(frozen=True)
class Fixture:
    text_size: int
    digest: str
    count: int
    order: str
    bus: str


LEASE = Fixture(26388, "1955ae22888bdf4012054e2b17e6a776e387e4a3fdace5d18d21525bc8cd5985",
                29774, "d7e68e1ac5825f68484fc4ced0e68b69714d0e2be410c16036949614b0b53299",
                "81482392efe344ae67913c46d7df474f37c6b5834d4e28dcf060143162543ff7")


def encode(image):
    obj = ESP32C6FirmwareImage()
    obj.entrypoint, obj.flash_mode, obj.flash_size_freq = BASE, 2, 0x20
    obj.max_rev_full = 99
    obj.segments = [ELFSection(b".text", BASE, image.text, 6),
                    ELFSection(b".rodata", RO, image.ro, 2)]
    raw = obj.save(None)
    parsed = ESP32C6FirmwareImage(BytesIO(raw))
    check(parsed.entrypoint == BASE and parsed.stored_digest == parsed.calc_digest and
          parsed.checksum == parsed.calculate_checksum() and
          [(s.addr, s.data) for s in parsed.segments] ==
          [(BASE, image.text), (RO, image.ro)], "unexpected network round trip")
    return raw


def inspect(raw, image, fixture):
    # Do not trust the writer's offsets, sizes, segment order or addresses.
    split = 32 + fixture.text_size
    end = split + 8 + 28
    tail = (end + 16) & ~15
    check(len(raw) == tail+32, "length")
    check(raw[:24] == bytes.fromhex("e902022000008040ee0000000d0000000063000000000001"),
          "profile or entry")
    check(raw[24:32] == pack("<II", 0x40800000, fixture.text_size), "first bounds")
    text = raw[32:split]
    check(text == image.text, "code")
    check(raw[split:split+8] == pack("<II", 0x4080c000, 28), "second bounds")
    ro = raw[split+8:end]
    check(ro == image.ro, "constants")
    check(raw[end:tail-1] == bytes(tail-1-end), "padding")
    check(raw[tail-1] == reduce(xor, text+ro, 0xef), "checksum")
    check(raw[tail:] == sha256(raw[:tail]).digest(), "digest")
    check(sha256(raw).hexdigest() == fixture.digest, "wrong fixture")
    return ((BASE, 32, text), (RO, split+8, ro))


def seal(image, fixture):
    raw = encode(image)
    check(raw == encode(image), "unstable image")
    return raw, inspect(raw, image, fixture)


def verify(image, fixture):
    raw, _ = seal(image, fixture)

    def reject(data, reason):
        try:
            inspect(data, image, fixture)
        except Rejected as exc:
            check(str(exc) == reason, "wrong boundary")
        else:
            raise AssertionError("missed " + reason)

    reject(raw[:-1], "length")
    reject(raw + b"\0", "length")
    start, split, tail = 0, 32+len(image.text), len(raw)-32
    for end, reason in [(24, "profile or entry"), (32, "first bounds"), (split, "code"),
                        (split+8, "second bounds"), (split+8+len(image.ro), "constants"),
                        (tail-1, "padding"), (tail, "checksum"), (len(raw), "digest")]:
        for i in range(start, end):
            reject(raw[:i] + bytes([raw[i] ^ (1 << (i % 8))]) + raw[i+1:], reason)
        start = end
    check(start == len(raw), "missing checks")
    print(len(raw), "bytes, one mutation per position and two length errors refused by host")


if __name__ == "__main__":
    verify(LeaseImage(Path(sys.argv[1])), LEASE)
