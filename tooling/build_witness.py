"""Build and account for the simulation-only RTC age probe; no flash image."""
import argparse
import json
import re
import runpy
import sys
from contextlib import redirect_stdout
from pathlib import Path

from elf_ledger import ROOT, read, require

RECORD = ROOT / "docs/firstlight/witness.json"


def inspect(tag, upstream=None):
    require(re.fullmatch("[a-z0-9]+", tag), "invalid build tag")
    out = ROOT / ".local" / f"supervised-witness-{tag}"
    if upstream is not None:
        build = runpy.run_path(str(ROOT / "tooling/build-supervised.py"))["build"]
        with redirect_stdout(sys.stderr):
            build(upstream.resolve(), out.name, "witness")
    return json.dumps(read("supervised", "witness", out), indent=2) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--build", type=Path, metavar="BLOOD_ESP")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = inspect(args.tag, args.build)
    if args.check:
        require(report == RECORD.read_text(), "different RTC witness ELF or ledger")
        print("Verified RTC age diagnostic and its executable byte ranges.")
    else:
        print(report, end="")
