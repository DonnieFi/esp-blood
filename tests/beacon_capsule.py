"""Independently frame the second fixed relay. All ESP bytes remain in memory."""
from functools import reduce
from hashlib import sha256
from operator import xor
from pathlib import Path
from struct import pack
import sys

from beacon_stage import BASE, HEADER, Pair
from firstlight_rv32 import Rejected, check
from relay_capsule import pack as encode

IDENTITY = "64bd483ff1441a223b615065cf9b4006df2919eb9344b01a363dc83d650a2d9f"


def inspect(raw, pair):
    check(len(raw) == 1680, "length")
    check(raw[:24] == bytes.fromhex("e902022000008240ee0000000d0000000063000000000001"),
          "profile or entry")
    check(raw[24:32] == pack("<II", BASE, 784), "first bounds")
    code = raw[32:816]
    check(code == pair.text + bytes(2), "relay or padding")
    check(raw[816:824] == pack("<II", HEADER, 816), "second bounds")
    block = raw[824:1640]
    check(block == pair.block, "payload or descriptor")
    check(raw[1640:1647] == bytes(7), "tail")
    check(reduce(xor, code + block, 0xef) == raw[1647], "checksum")
    check(sha256(raw[:1648]).digest() == raw[1648:], "digest")
    check(sha256(raw).hexdigest() == IDENTITY, "unknown fixture")
    return ((BASE, 32, code), (HEADER, 824, block))


def seal(pair):
    raw = encode(pair)
    check(raw == encode(pair), "unstable image")
    return raw, inspect(raw, pair)


def verify(pair):
    raw, _ = seal(pair)

    def reject(data, reason):
        try:
            inspect(data, pair)
        except Rejected as exc:
            check(str(exc) == reason, "wrong boundary")
        else:
            raise AssertionError("missed " + reason)

    reject(raw[:-1], "length")
    reject(raw + b"\0", "length")
    start = 0
    for end, reason in [(24, "profile or entry"), (32, "first bounds"),
                        (816, "relay or padding"), (824, "second bounds"),
                        (1640, "payload or descriptor"), (1647, "tail"),
                        (1648, "checksum"), (1680, "digest")]:
        for i in range(start, end):
            reject(raw[:i] + bytes([raw[i] ^ (1 << (i % 8))]) + raw[i+1:], reason)
        start = end
    check(start == len(raw), "missing envelope checks")
    print(len(raw), "bytes, one mutation per position and two length errors refused offline")


if __name__ == "__main__":
    verify(Pair(*map(Path, sys.argv[1:])))
