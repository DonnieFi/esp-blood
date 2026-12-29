"""Replay a captured M3 flash boot with changed chunks, bytes and timings."""
import json
import sys
from pathlib import Path

from flash_boot import capture, require, verify


def check(image, first, second):
    positive = verify(image, first, second)
    ram = image[:2] + b"\x00\x20" + image[4:]
    for inputs in ((ram, first, second), (image, second, first), (image, first, first)):
        try:
            verify(*inputs)
        except ValueError:
            continue
        raise AssertionError("Accepted wrong image, run order or duplicate capture")
    rows = [(ns, side, b) for ns, side, text in map(json.loads, second.splitlines())
            for b in bytes.fromhex(text)]

    def trace(events):
        return b"".join((json.dumps([ns, s, f"{b:02x}"]) + "\n").encode() for ns, s, b in events)

    split = capture(trace(rows), 512)
    require(all(k == "trace" or v == positive["reset2"][k] for k, v in split.items()),
            "Chunk-dependent result")
    wire = bytes(byte for _, _, byte in rows)
    rejected = 0

    def reject(events):
        nonlocal rejected
        try:
            capture(trace(events), 512)
        except ValueError:
            rejected += 1
            return
        raise AssertionError("Accepted damaged trace")

    for token in (b"cause:2", b"mode:(3", b"0x40100000", b"len 340", b"chksum 0xc9",
                  b"csum 0xc9", b"BLOOD", b"H1", b"PINX", b"PIH0\nNG", b"PONG"):
        i = wire.index(token) + len(token) - 1
        ns, side, value = rows[i]
        reject(rows[:i] + [(ns, side, value ^ 1)] + rows[i + 1:])

    reply = wire.index(b"PONG\n")
    reject(rows[:reply] + rows[reply + 5:])
    reject(rows[:reply] + rows[reply:reply + 5] + rows[reply:])
    beat = wire.index(b"H1\n")
    reject(rows[:beat] + rows[beat + 3:])
    boot = rows[:wire.index(b"BLOOD\n")]
    reject(rows[:beat] + [(rows[beat][0], s, b) for _, s, b in boot] + rows[beat:])
    reject(rows[:beat] + [(rows[beat][0], "tx", 80)] + rows[beat:])
    reject(rows[:-1])
    reject(rows[:-1] + [(0, "rx", 10)])
    for i in (beat, wire.rindex(b"H1\n")):
        reject(rows[:i] + [(ns + 5_000_000_000, s, b) for ns, s, b in rows[i:]])
    reject(rows + [(rows[-1][0], "rx", 13)])
    print(f"PASS: byte-at-a-time replay, 3 bad input sets and {rejected} trace mutations")


if __name__ == "__main__":
    require(len(sys.argv) == 4, "usage: flash_cases.py FLASH_IMAGE TRACE_16 TRACE_512")
    check(*(Path(p).read_bytes() for p in sys.argv[1:]))
