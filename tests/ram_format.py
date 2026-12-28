"""Strict independent reader for one in-memory C6 direct SRAM fixture, not a ROM emulator."""
from functools import reduce
from hashlib import sha256
from operator import xor
from struct import unpack_from


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def inspect(raw, text):
    """Admit exactly one encoding of the reviewed, separately pinned text."""
    require(0 < len(text) <= 0xC000 and len(text) % 2 == 0, "text length")
    require(64 <= len(raw) <= 0x8000 and len(raw) % 16 == 0, "frame length")
    require(raw[:4] == bytes.fromhex("e9010220"), "image profile")
    require(raw[8:24] == bytes.fromhex("ee0000000d0000000063000000000001"), "C6 metadata")
    entry, = unpack_from("<I", raw, 4)
    addr, size = unpack_from("<II", raw, 24)
    require(entry == addr == 0x40800000, "load or entry")
    require(size == (len(text) + 3) & ~3 and addr + size <= 0x4080C000, "RX extent")
    stop = 32 + size
    tail = (stop + 16) & ~15
    require(tail + 32 == len(raw) and not any(raw[stop:tail-1]), "envelope tail")
    payload = raw[32:stop]
    require(reduce(xor, payload, 0xEF) == raw[tail-1], "checksum")
    require(sha256(raw[:tail]).digest() == raw[tail:], "digest")
    require(payload == text + bytes(size - len(text)), "unreviewed data")
    return entry, addr, bytes(payload)
