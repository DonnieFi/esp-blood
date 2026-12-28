"""Independent C6 encoding boundary for the two-stack self-test. Memory only."""
from functools import reduce
from hashlib import sha256
from operator import xor
from pathlib import Path
from struct import pack
import sys
from types import SimpleNamespace

from duet_contract import BASE, RO
from duet_confirmed import Confirmed as Image
from firstlight_rv32 import Rejected, check
from wake_capsule import encode

SIZE = 25108
SPLIT = 32 + SIZE
END = SPLIT + 8 + 16
TAIL = (END+16) & ~15
DIGEST = "5f037e858b3b51f768e3b54b4c445870eac31c0eafa02251844d6a28e261713d"


def inspect(image, raw):
    check(len(raw) == TAIL+32, "length")
    check(raw[:24] == bytes.fromhex("e902022000008040ee0000000d0000000063000000000001"), "profile")
    check(raw[24:32] == pack("<II", BASE, SIZE), "code extent")
    check(raw[32:SPLIT] == image.text, "code")
    check(raw[SPLIT:SPLIT+8] == pack("<II", RO, 16), "constant extent")
    check(raw[SPLIT+8:END-2] == image.ro, "constants")
    check(raw[END-2:END] == bytes(2), "word padding")
    check(raw[END:TAIL-1] == bytes(TAIL-1-END), "trailer padding")
    check(raw[TAIL-1] == reduce(xor, image.text+image.ro, 0xef), "checksum")
    check(raw[TAIL:] == sha256(raw[:TAIL]).digest(), "digest")
    check(sha256(raw).hexdigest() == DIGEST, "unexpected fixture")
    return ((BASE, 32, raw[32:SPLIT]), (RO, SPLIT+8, raw[SPLIT+8:END]))


def seal(image):
    # ESP segment word alignment, not extra application constants.
    source = SimpleNamespace(text=image.text, ro=image.ro+bytes(2))
    raw = encode(source)
    check(raw == encode(source), "encoder drift")
    return raw, inspect(image, raw)


def exercise(image):
    raw, _ = seal(image)

    def reject(data, reason):
        try:
            inspect(image, data)
        except Rejected as exc:
            check(str(exc) == reason, "unexpected refusal")
        else:
            raise AssertionError("accepted changed " + reason)

    reject(raw[:-1], "length")
    reject(raw + bytes(1), "length")
    i = 0
    for stop, label in ((24, "profile"), (32, "code extent"), (SPLIT, "code"),
                        (SPLIT+8, "constant extent"), (END-2, "constants"), (END, "word padding"),
                        (TAIL-1, "trailer padding"), (TAIL, "checksum"), (TAIL+32, "digest")):
        while i < stop:
            reject(raw[:i]+bytes([raw[i] ^ (1 << (i % 8))])+raw[i+1:], label)
            i += 1
    check(i == len(raw), "incomplete mutations")
    print(len(raw), "one-bit changes and two length changes rejected in host memory")


if __name__ == "__main__":
    exercise(Image(Path(sys.argv[1])))
