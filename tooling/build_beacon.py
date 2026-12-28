"""Build or verify the one-shot First Light observation, never a flash image."""
import argparse
from contextlib import redirect_stdout
import json
from pathlib import Path
import re
import runpy
import sys

from elf_ledger import ROOT, read, require

RECORD = ROOT / "docs/firstlight/beacon.json"


def folder(tag):
    require(re.fullmatch("[a-z0-9]+", tag), "bad build tag")
    return ROOT / ".local" / f"supervised-beacon-{tag}"


def inspect(tag, upstream=None):
    out = folder(tag)
    if upstream is not None:
        build = runpy.run_path(str(ROOT / "tooling/build-supervised.py"))["build"]
        with redirect_stdout(sys.stderr):
            build(upstream.resolve(), out.name, "beacon")
    return json.dumps(read("supervised", "beacon", out), indent=2) + "\n"


def verified(tag):
    require(inspect(tag) == RECORD.read_text(), "unrecognized beacon ELF or ledger")
    return folder(tag) / "supervised.elf"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--build", type=Path, metavar="BLOOD_ESP")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = inspect(args.tag, args.build)
    if args.check:
        require(report == RECORD.read_text(), "unrecognized beacon ELF or ledger")
        print("Matched one-shot Blood application and its executable byte ranges.")
    else:
        print(report, end="")
