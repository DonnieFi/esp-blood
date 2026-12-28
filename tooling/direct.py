"""Build and attribute an offline First Light SRAM experiment. Never emits a flash image."""
import argparse
from contextlib import redirect_stdout
import json
from pathlib import Path
import re
import runpy
import sys

from elf_ledger import ROOT, read, require

PROBES = ("arrival", "owned", "inherited")


def ledger(probe, suffix, upstream):
    require(probe in PROBES and re.fullmatch("[a-z0-9]+", suffix), "unknown probe or invalid tag")
    name = f"supervised-{probe}-{suffix}"
    if upstream is not None:
        build = runpy.run_path(str(ROOT / "tooling/build-supervised.py"))["build"]
        with redirect_stdout(sys.stderr):
            build(upstream.resolve(), name, probe)
    return read("supervised", probe, ROOT / ".local" / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("probe", choices=PROBES)
    parser.add_argument("tag")
    parser.add_argument("--build", type=Path, metavar="BLOOD_ESP")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    record = json.dumps(ledger(args.probe, args.tag, args.build), indent=2) + "\n"
    if args.check:
        expected = ROOT / "docs/firstlight" / f"direct-{args.probe}.json"
        require(record == expected.read_text(), "unexpected direct boot ledger")
        print("Matched", args.probe, "ELF identity and byte attribution.")
    else:
        print(record, end="")
