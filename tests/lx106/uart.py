"""Offline M2 verifier. Takes no serial port and sends no commands."""
import hashlib
import json
import statistics
import struct
import sys
from collections import deque
from itertools import pairwise
from pathlib import Path

IMAGE = "def832018c99e6f232d73a092e7a506461a5209bba94966512f6097d958f31cc"
BOOT = b"\r\n ets Jan  8 2013,rst cause:2, boot mode:(1,6)\r\n\r\n"
DOWNLOAD_LOGS = (BOOT, BOOT.replace(b"(1,6)", b"(1,7)"))
PROBES = {2: b"PINX", 3: b"PI", 4: b"NG", 10: b"PING", 173: b"PING", 337: b"PING", 501: b"PING"}
BEATS = 512


def require(ok, why):
    if not ok:
        raise ValueError(why)


def summary(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def verify(image, boot, trace):
    require(summary(image)["sha256"] == IMAGE, "Not the M1 file")
    require(boot in DOWNLOAD_LOGS, "Not an approved 74880 baud downloader boot")
    # Each JSON line: [monotonic nanoseconds since start, "tx" or "rx", hex].
    wire = {"tx": bytearray(), "rx": bytearray()}
    stream = deque()
    last = -1
    for line in trace.splitlines():
        ns, side, text = json.loads(line)
        require(type(ns) is int and ns >= last and side in wire, "Invalid event")
        chunk = bytes.fromhex(text)
        require(chunk and text == chunk.hex(), "Non-canonical hex or empty event")
        wire[side].extend(chunk)
        stream.extend((side, v, ns) for v in chunk)
        last = ns

    def take(side):
        require(stream and stream[0][0] == side, "Missing or out-of-order " + side)
        _, value, ns = stream.popleft()
        return value, ns

    def expect(side, data):
        for v in data:
            got, ns = take(side)
            require(v == got, "Unexpected byte on " + side)
        return ns

    def packet(side):
        expect(side, b"\xc0")
        body = bytearray()
        while True:
            v, ns = take(side)
            if v == 0xc0:
                return bytes(body), ns
            if v == 0xdb:
                escaped, _ = take(side)
                require(escaped in (0xdc, 0xdd), "Bad SLIP escape")
                v = 0xc0 if escaped == 0xdc else 0xdb
            body.append(v)

    # Match the unescaped MEM_BEGIN, MEM_DATA and MEM_END requests. Check
    # every segment byte, not just the non-cryptographic ROM checksum.
    segment = image[16:356]
    commands = (
        (5, 0, struct.pack("<4I", 340, 1, 0x1800, 0x40100000)),
        (7, image[-1], struct.pack("<4I", 340, 0, 0, 0) + segment),
        (6, 0, struct.pack("<2I", 0, 0x40100040)),
    )
    for op, checksum, data in commands:
        request, sent = packet("tx")
        require(request == struct.pack("<BBHI", 0, op, len(data), checksum) + data,
                f"Wrong RAM request {op}")
        reply, _ = packet("rx")
        require(len(reply) == 10 and reply[:4] == bytes([1, op, 2, 0]) and reply[8:] == b"\0\0",
                f"Wrong ROM reply {op}")

    ack_bytes = len(wire["rx"]) - sum(side == "rx" for side, _, _ in stream)
    app = wire["rx"][ack_bytes:]
    banner = expect("rx", b"BLOOD\n")
    beats, latency = [], []
    for i in range(1, BEATS + 1):
        beats.append(expect("rx", b"H1\n" if i % 2 else b"H0\n"))
        if i in PROBES:
            start = expect("tx", PROBES[i])
            if PROBES[i] in (b"NG", b"PING"):
                latency.append(expect("rx", b"PONG\n") - start)
    require(not stream, "Trailing traffic")
    gaps = [y - x for x, y in pairwise(beats)]
    middle = statistics.median(gaps)
    require(sent < banner < beats[0] < sent + 2 * middle, "Startup interruption")
    require(min(gaps) > 0 and max(gaps) < 2 * middle, "Heartbeat interruption")
    require(0 < min(latency) and max(latency) < middle, "PONG timing")
    return {
        "boot": summary(boot), "trace": summary(trace), "tx": summary(wire["tx"]),
        "rx": summary(wire["rx"]), "rom_rx_bytes": ack_bytes, "application": summary(app),
        "image_sha256": IMAGE, "heartbeats": len(beats), "pongs": len(latency),
        "banner_after_mem_end_ns": banner - sent, "first_to_last_heartbeat_ns": beats[-1] - beats[0],
        "gap_ns": {"min": min(gaps), "median": middle, "max": max(gaps)},
        "pong_ns": latency,
    }


if __name__ == "__main__":
    require(len(sys.argv) == 4, "usage: uart.py IMAGE BOOT_74880 TRACE_115200")
    print(json.dumps(verify(*(Path(p).read_bytes() for p in sys.argv[1:])), indent=2, sort_keys=True))
