"""Two-segment C6 relay fixture. All data stays in memory; no device or image output."""
import argparse
from functools import reduce
from hashlib import sha256
from io import BytesIO
from operator import xor
from pathlib import Path
from struct import unpack_from

import esptool
from esptool.bin_image import ELFSection, ESP32C6FirmwareImage

from firstlight_rv32 import Rejected, check
from relay_rv32 import BASE, HEADER, Inputs


def pack(inputs):
    check(esptool.__version__ == "5.7.0", "need esptool 5.7.0")
    image = ESP32C6FirmwareImage()
    image.entrypoint, image.flash_mode, image.flash_size_freq = BASE, 2, 0x20
    image.max_rev_full = 99
    image.segments = [ELFSection(b".text", BASE, inputs.text, 6),
                      ELFSection(b".rodata", HEADER, inputs.block, 2)]
    raw = image.save(None)
    parsed = ESP32C6FirmwareImage(BytesIO(raw))
    check(parsed.entrypoint == BASE and parsed.stored_digest == parsed.calc_digest and
          parsed.checksum == parsed.calculate_checksum() and
          [(s.addr, s.data) for s in parsed.segments] ==
          [(BASE, inputs.text+bytes(2)), (HEADER, inputs.block)], "esptool round trip")
    return raw


def inspect(raw, inputs):
    """No descriptor address or length is trusted to choose a window."""
    check(len(raw) == 2192, "frame size")
    check(raw[:4] == bytes.fromhex("e9020220") and
          raw[8:24] == bytes.fromhex("ee0000000d0000000063000000000001"), "image profile")
    check(unpack_from("<I", raw, 4)[0] == BASE, "relay entry")
    check(unpack_from("<II", raw, 24) == (BASE, 784), "first segment")
    code = raw[32:816]
    check(code == inputs.text+bytes(2), "unreviewed relay")
    check(unpack_from("<II", raw, 816) == (HEADER, 1328), "second segment")
    block = raw[824:2152]
    check(block == inputs.block, "unreviewed block")
    check(raw[2152:2159] == bytes(7), "tail fill")
    check(reduce(xor, code+block, 0xef) == raw[2159], "image checksum")
    check(sha256(raw[:2160]).digest() == raw[2160:], "image digest")
    return ((BASE, 32, code), (HEADER, 824, block))


def seal(inputs):
    raw = pack(inputs)
    check(raw == pack(inputs), "unstable C6 encoding")
    return raw, inspect(raw, inputs)


def verify(inputs):
    raw, _ = seal(inputs)
    mutations = [(raw[:-1], "frame size"), (raw+b"\0", "frame size")]
    for lo, hi, reason in ((0, 4, "image profile"), (4, 8, "relay entry"),
                           (8, 24, "image profile"), (24, 32, "first segment"),
                           (32, 816, "unreviewed relay"), (816, 824, "second segment"),
                           (824, 2152, "unreviewed block"), (2152, 2159, "tail fill"),
                           (2159, 2160, "image checksum"), (2160, 2192, "image digest")):
        for n in range(lo, hi):
            mutations.append((raw[:n] + bytes([raw[n] ^ (1 << (n % 8))]) + raw[n+1:], reason))
    for bad, reason in mutations:
        try:
            inspect(bad, inputs)
        except Rejected as exc:
            check(str(exc) == reason, "wrong frame rejection")
        else:
            raise AssertionError("accepted " + reason)
    print(f"{len(raw)} in-memory bytes, two segments; {len(mutations)} host-reader controls.")
    print("Fixture SHA-256", sha256(raw).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("loader", type=Path)
    parser.add_argument("app", type=Path)
    args = parser.parse_args()
    verify(Inputs(args.loader, args.app))
