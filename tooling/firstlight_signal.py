"""Decode one C6 Signal record (stdin only), or verify the standalone ELF."""
import argparse
import json
import re
import sys
from binascii import crc_hqx
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "docs/firstlight/signal.json"


def decode(data):
    """No serial access, arbitrary log replay, timestamp or freshness claim."""
    if len(data) > 8192 or data.count(b"FL2") != 1:
        raise ValueError("expected one complete FL2 line in one short boot capture")
    prefix, sep, line = data.partition(b"FL2:")
    if not sep or (prefix and not prefix.endswith(b"\n")):
        raise ValueError("missing FL2 line boundary")
    if any(len(re.findall(rb"(?m)^[ \t]*" + kind, prefix)) > 1
           for kind in (rb"(?:ESP-ROM:|ROM boot)", rb"rst:0x")):
        raise ValueError("multiple boot banners")
    if not re.fullmatch(rb"[0-9A-F]{47}\n", line):
        raise ValueError("incomplete or extra data after FL2")
    if crc_hqx(b"FL2:" + line[:43], 0xFFFF) != int(line[43:47], 16):
        raise ValueError("FL2 checksum mismatch")
    cause, divisor, config, hold, old, last = (
        int(line[a:b], 16) for a, b in ((0, 2), (2, 3), (3, 11), (11, 19), (19, 31), (31, 43))
    )
    if cause not in (1, 33) or divisor > 3:
        raise ValueError("unexpected reset or delay selector")
    return {"cause": cause & 31, "core_reset_flag": cause >> 5,
            "delay_selector": divisor, "config0": f"0x{config:08x}", "stage0_hold": hold,
            "rtc_buf1": old, "rtc_buf0": last, "increasing": last > old}


def verify(tag, build=None):
    # Keep decoding independent of the cross compiler and its Python dependencies.
    import runpy

    from elf_ledger import read

    if not re.fullmatch("[a-z0-9]+", tag):
        raise ValueError("bad build tag")
    out = ROOT / ".local" / f"supervised-signal-{tag}"
    if build:
        script = ROOT / "tooling/build-supervised.py"
        runpy.run_path(str(script))["build"](build.resolve(), out.name, "signal")
    if json.dumps(read("supervised", "signal", out), indent=2) + "\n" != RECORD.read_text():
        raise ValueError("unexpected signal image or ledger")
    print("Verified the Signal ELF and executable byte ranges; no image exported.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", metavar="TAG")
    parser.add_argument("--build", type=Path)
    args = parser.parse_args()
    try:
        if args.verify:
            verify(args.verify, args.build)
        elif args.build:
            parser.error("use --build only with --verify TAG")
        else:
            print(json.dumps(decode(sys.stdin.buffer.read(8193)), sort_keys=True))
            print("Record only. Neither a time allowance nor permission to start the LEDs.")
    except ValueError as exc:
        sys.exit(str(exc))
