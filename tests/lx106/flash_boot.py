"""Verify two external-reset-to-Blood UART traces offline. No device I/O."""
import json
import re
import statistics
import sys
from itertools import pairwise
from pathlib import Path

from uart import BEATS, PROBES, require, summary

FLASH = "27efcc9ea5c3f7632b3470875cadc216c9e8fff95f3283b4805f37f9df1a8df4"


def capture(trace, count):
    # Host-relative monotonic nanoseconds at RX completion / TX start.
    # Keep the timestamp of each byte so read chunk boundaries don't matter.
    wire = {"tx": bytearray(), "rx": bytearray()}
    sequence = []
    last = 0
    for line in trace.splitlines():
        ns, side, hexdata = json.loads(line)
        require(type(ns) is int and ns >= last and side in wire, "Event order")
        chunk = bytes.fromhex(hexdata)
        require(chunk and hexdata == chunk.hex(), "Non-canonical event")
        wire[side].extend(chunk)
        sequence.extend((side, byte, ns) for byte in chunk)
        last = ns

    rom, marker, body = bytes(wire["rx"]).partition(b"BLOOD\n")
    require(marker, "Missing application banner")
    boot = re.fullmatch(
        rb"\r\n ets Jan  8 2013,rst cause:2, boot mode:\(3,([0-7])\)\r\n\r\n"
        rb"load 0x40100000, len 340, room 16 *\r\ntail 4 *\r\n"
        rb"chksum 0xc9\r\ncsum 0xc9\r\n", rom)
    require(boot, "Expected one external SPI boot, IRAM load and matching ROM checksums")

    events = iter(sequence)

    def expect(side, data):
        for byte in data:
            event = next(events, None)
            require(event and event[:2] == (side, byte), "Wrong or missing " + side + " byte")
        return event[2]

    expect("rx", rom)
    banner = expect("rx", marker)
    beats, pongs = [], []
    for i in range(1, count + 1):
        beats.append(expect("rx", b"H1\n" if i % 2 else b"H0\n"))
        if i in PROBES:
            sent = expect("tx", PROBES[i])
            if PROBES[i] in (b"NG", b"PING"):
                pongs.append(expect("rx", b"PONG\n") - sent)
    require(next(events, None) is None, "Extra traffic")
    gaps = [y - x for x, y in pairwise(beats)]
    median = statistics.median(gaps)
    require(0 < banner < beats[0] < 2 * median, "Unverified startup timing")
    require(490_000_000 <= median <= 510_000_000 and min(gaps) > median / 2
            and max(gaps) < 1.5 * median, "Heartbeat cadence")
    require(0 < min(pongs) and max(pongs) < median, "PONG timing")
    return {
        "boot_mode": "3," + boot[1].decode(), "rom": summary(rom),
        "trace": summary(trace), "application": summary(marker + body),
        "rx": summary(wire["rx"]), "tx": summary(wire["tx"]),
        "heartbeats": len(beats), "pongs": len(pongs), "pong_ns": pongs,
        "banner_ns": banner, "first_to_last_heartbeat_ns": beats[-1] - beats[0],
        "gap_ns": {"min": min(gaps), "median": median, "max": max(gaps)},
    }


def verify(image, first, second):
    require(summary(image)["sha256"] == FLASH, "Wrong image")
    return {"image": summary(image), "baud": 74880,
            "reset1": capture(first, 16), "reset2": capture(second, BEATS)}


if __name__ == "__main__":
    require(len(sys.argv) == 4, "usage: flash_boot.py FLASH_IMAGE TRACE_16 TRACE_512")
    print(json.dumps(verify(*(Path(p).read_bytes() for p in sys.argv[1:])), indent=2, sort_keys=True))
