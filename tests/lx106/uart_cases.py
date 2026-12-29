"""Mutation checks on a valid, supplied UART evidence set. No hardware access."""
import json
import sys
from pathlib import Path

from uart import DOWNLOAD_LOGS, require, verify


def check(image, boot, trace):
    report = verify(image, boot, trace)
    # Replay in single-byte chunks so probes can straddle read boundaries.
    events = [(ns, side, byte) for ns, side, hexdata in map(json.loads, trace.splitlines())
              for byte in bytes.fromhex(hexdata)]

    def encode(rows):
        return b"".join((json.dumps([ns, side, f"{v:02x}"]) + "\n").encode()
                        for ns, side, v in rows)

    split = verify(image, boot, encode(events))
    for key, value in report.items():
        require(key == "trace" or split[key] == value, "Read chunk dependence")

    def reject(label, rows=events, file=image, rom=boot):
        try:
            verify(file, rom, encode(rows))
        except ValueError:
            return
        raise AssertionError("Accepted " + label)

    def flip(label, side, offset):
        rows = list(events)
        i = [i for i, row in enumerate(rows) if row[1] == side][offset]
        ns, direction, byte = rows[i]
        rows[i] = (ns, direction, byte ^ 1)
        reject(label, rows)

    reject("wrong image", file=image[:-1])
    for sample in DOWNLOAD_LOGS:
        require(verify(image, sample, trace)["application"] == report["application"], "ROM variant")
    reject("wrong boot mode", rom=boot.replace(b"(1,", b"(3,"))
    reject("unapproved secondary field", rom=DOWNLOAD_LOGS[0].replace(b"(1,6)", b"(1,5)"))
    reject("watchdog reset", rom=boot.replace(b"cause:2", b"cause:4"))
    flip("RAM address", "tx", 22)
    flip("segment byte", "tx", 120)
    flip("entry point", "tx", -29)
    flip("ROM status", "rx", 9)
    ack = report["rom_rx_bytes"]
    flip("banner", "rx", ack)
    flip("pad stuck high", "rx", ack + 10)
    flip("challenge", "tx", -1)
    wire = bytes(row[2] for row in events)
    pong = wire.index(b"PONG\n")
    reject("lost PONG", events[:pong] + events[pong + 5:])
    reject("extra PONG", events[:pong] + events[pong:pong + 5] + events[pong:])
    beat = wire.index(b"H1\nH0\n")
    reject("lost heartbeat", events[:beat] + events[beat + 3:])
    t = events[beat][0]
    reject("new boot", events[:beat] + [(t, "rx", v) for v in boot] + events[beat:])
    reject("truncation", events[:-1])
    reject("clock reversal", events[:-1] + [(0, "rx", 10)])
    reject("long pause", events[:beat] + [(ns + 5_000_000_000, side, v)
                                        for ns, side, v in events[beat:]])
    further = wire.rindex(b"H1\nH0\n")
    reject("steady-state interruption", events[:further] +
           [(ns + 5_000_000_000, side, v) for ns, side, v in events[further:]])
    print("PASS: byte-at-a-time replay and 19 evidence mutations")


if __name__ == "__main__":
    require(len(sys.argv) == 4, "usage: uart_cases.py IMAGE BOOT_74880 TRACE_115200")
    check(*(Path(p).read_bytes() for p in sys.argv[1:]))
