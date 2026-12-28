"""Independent length oracle for Tear. Synthetic bytes only; no ELF or board needed."""
from hashlib import sha256
from random import Random
from struct import pack
import sys

from ram_format import inspect


def fixture(text):
    data = bytearray(text)
    while len(data) % 4:
        data.append(0)
    frame = bytearray.fromhex("e901022000008040ee0000000d0000000063000000000001")
    frame.extend(pack("<II", 0x40800000, len(data)))
    frame.extend(data)
    while len(frame) % 16 != 15:
        frame.append(0)
    checksum = 0xEF
    for b in data:
        checksum ^= b
    frame.append(checksum)
    frame.extend(sha256(frame).digest())
    return frame


def reject(frame, text):
    try:
        inspect(frame, text)
    except ValueError:
        return
    raise AssertionError("unexpected acceptance")


def exercise(length, seed):
    rng = Random(seed)
    text = rng.randbytes(length)
    frame = fixture(text)
    # 32 header bytes, 32 digest bytes, one checksum byte; data is
    # word-aligned and the whole image is at most 32 KiB.
    if length == 0 or length % 2 or length > 32700:
        reject(frame, text)
        return
    entry, start, data = inspect(frame, text)
    if entry != start or start != 0x40800000 or data != text.ljust((length + 3) // 4 * 4, b"\0"):
        raise AssertionError("changed entry or payload")
    changed = bytearray(text)
    changed[rng.randrange(length)] ^= 1 << rng.randrange(8)
    # Validly reserialized but different instructions must not be accepted.
    reject(fixture(changed), text)
    frame[rng.randrange(len(frame))] ^= 1 << rng.randrange(8)
    reject(frame, text)


if __name__ == "__main__":
    exercise(int(sys.argv[1]), int(sys.argv[2]))
