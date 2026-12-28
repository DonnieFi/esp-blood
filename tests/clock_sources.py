"""Compare the standalone assembly clock reference and two fresh Blood builds. No I/O device."""
import argparse
import json
import re
import sys
from pathlib import Path

import runtime_rv32 as reference
from elftools.elf.elffile import ELFFile

sys.path.insert(0, str(reference.ROOT / "tooling"))
import clock_roots as clock
from elf_ledger import digest, require

ORIGINAL = "3145734d1d253c186e34080fe16ca1344bfc6719f17ce6d6f9e4df88bcba37f9"


def verify(be, tag):
    require(re.fullmatch(r"[a-z0-9]+", tag), "choose a lowercase alphanumeric tag")
    paths = [reference.ROOT / ".local" / ("tick-"+tag+k) for k in ("ref", "a", "b")]
    require(all(not p.exists() and not p.is_symlink() for p in paths), "choose a fresh output tag")
    old, first, second = paths
    old.mkdir(parents=True)
    control = reference.build(be, old)
    require(digest(control.read_bytes()) == ORIGINAL, "different historical probe")
    expected = json.loads(clock.PIN.read_bytes())
    for suffix in "ab":
        require(clock.build(be, tag+suffix) == expected, "Blood clock receipt mismatch")
    for name in expected["sha256"]:
        require((first / name).read_bytes() == (second / name).read_bytes(), "different artifact: "+name)
    raw = (first / "irq-raw.ll").read_text()
    marker = "  call void () @__blood_c6_resume()\n"
    require(raw.count(marker) == 1, "missing terminal Blood operation")
    try:
        clock.interrupt(raw.replace(marker, ""))
    except ValueError as error:
        require(str(error) == "unexpected interrupt exits", "unrelated rejection")
    else:
        raise ValueError("ordinary return accepted as machine interrupt")
    for path in (control, first / "clock.elf", second / "clock.elf"):
        with path.open("rb") as stream:
            reference.exercise(ELFFile(stream))
    print("Matched", len(expected["sha256"]), "clock artifacts. Missing resume rejected.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("tag")
    args = parser.parse_args()
    verify(args.blood_esp.resolve(), args.tag)
