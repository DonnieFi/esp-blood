"""Stage a separate station with a synchronous SRAM response at each OPEN."""
import argparse
import json
from pathlib import Path
import re
from subprocess import check_output

import build_air as port
from build_air import ROOT, REV, check, digest
import build_airnet as lab
import build_lease as lease

PATCH = ROOT / "runtime/wake/main.blood.patch"
BEFORE = "16eafa74bb61690a8a77de061defd61ec6ff543a5f72a7bf08b4bdb7ba02d1a7"
AFTER = "e713b1a765cdda5a497a84e3377e084640912bda503a777729e2a6012613b0f6"


def publish(source):
    check(digest(source) == BEFORE, "unexpected staged application")
    patch = PATCH.read_bytes()
    check(patch.startswith(b"--- a/main.blood\n+++ b/main.blood\n") and patch.count(b"+++ ") == 1,
          "unexpected patch target")
    # Supply only this one file and capture stdout; never patch the repository.
    result = check_output(["patch", "--batch", "--forward", "--quiet", "--posix", "--fuzz=0",
                           "--reject-file=-", "--output=-", source], input=patch)
    source.write_bytes(result)
    check(digest(source) == AFTER, "unexpected publication delta")


def build(upstream, tag):
    check(re.fullmatch("[a-z0-9]+", tag), "fresh lowercase alphanumeric tag required")
    control = ROOT / "docs/firstlight/lease.json"
    proof = json.loads(control.read_text())
    files = [*sorted(lab.APP.glob("*.blood")), lab.CLIENT, Path(lab.__file__).resolve(),
             ROOT / "docs/firstlight/airnet.json", lease.POLICY / "LICENSE.blood-esp",
             *(lease.POLICY / (f+".patch") for f in lease.AFTER), Path(lease.__file__).resolve()]
    captured = {**port.dependencies(), **{p: digest(p) for p in files}}
    check({str(p.relative_to(ROOT)): h for p, h in captured.items()} == proof["inputs"],
          "different reference inputs")
    captured.update({p: digest(p) for p in (control, PATCH, Path(__file__).resolve())})
    rt, ref = port.toolchain(upstream)
    notice = check_output(["git", "--no-replace-objects", "show", REV+":LICENSE"], cwd=upstream)
    check(notice == (lease.POLICY / "LICENSE.blood-esp").read_bytes(), "upstream notice")
    out = ROOT / ".local" / ("wake-" + tag)
    out.mkdir(parents=True, exist_ok=False)
    pins = lab.stage(upstream, out)
    lease.overlay(out / "ws/blood_net", pins, proof)
    check({**port.PINS, **pins} == proof["upstream"], "different upstream bytes")
    publish(out / "ws/ether/main.blood")
    roots = lab.prepare(rt, out)
    inputs = ["_start.ll", "ether.ll", "trap.ll", "moves.ll", "globals.ll", "target.ll", "air.ll"]
    port.emit(out, ref, roots, pins, inputs, captured, "RV32 frame lab: synchronous publication")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("blood_esp", type=Path)
    p.add_argument("tag")
    a = p.parse_args()
    build(a.blood_esp.resolve(), a.tag)
