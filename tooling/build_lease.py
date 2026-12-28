"""Stage PR 10's offline frame lab and apply two exact Blood-only DHCP deltas."""
import argparse
import json
from pathlib import Path
import re
from subprocess import check_output

import build_air as port
from build_air import ROOT, REV, check, digest
import build_airnet as lab

POLICY = ROOT / "runtime/lease"
AFTER = {
    "dhcp.blood": "c9cae6677e2a58acba484d168d7afd3ef8b268754710bf0db84e44cd76f9dec9",
    "stack.blood": "c29973625649523bd34ccc480a37e954b3b605a5b22b6f2f939c7f668f94dfb9",
}


def overlay(library, pins, reference):
    check(set(pins) == {p for p in reference["upstream"] if p.startswith("net/")}, "upstream set")
    for key, sha in pins.items():
        check(reference["upstream"][key] == sha == digest(library / Path(key).name), "source drift")
    for name, expected in AFTER.items():
        patch = (POLICY / (name + ".patch")).read_bytes()
        check(patch.startswith(f"--- a/{name}\n+++ b/{name}\n".encode()) and patch.count(b"+++ ") == 1,
              "single-file patch")
        command = ["patch", "--batch", "--forward", "--fuzz=0", "--unified",
                   "--no-backup-if-mismatch", "--reject-file=-", name]
        for args in (["--dry-run"], []):
            check_output(command + args, input=patch, cwd=library)
        check(digest(library / name) == expected, "patched digest")
        pins["candidate/blood_net/" + name] = expected


def build(upstream, tag):
    check(re.fullmatch("[a-z0-9]+", tag), "fresh lowercase alphanumeric tag required")
    control = ROOT / "docs/firstlight/airnet.json"
    files = [*sorted(lab.APP.glob("*.blood")), lab.CLIENT, Path(lab.__file__).resolve(), control,
             POLICY / "LICENSE.blood-esp", *(POLICY / (f+".patch") for f in AFTER), Path(__file__).resolve()]
    captured = {**port.dependencies(), **{p: digest(p) for p in files}}
    reference = json.loads(control.read_text())
    check({str(p.relative_to(ROOT)): h for p, h in captured.items()}.items() >= reference["inputs"].items(),
          "changed reference inputs")
    rt, ref = port.toolchain(upstream)
    license_text = check_output(["git", "--no-replace-objects", "show", REV+":LICENSE"], cwd=upstream)
    check(license_text == (POLICY / "LICENSE.blood-esp").read_bytes(), "upstream notice")
    out = ROOT / ".local" / ("lease-" + tag)
    out.mkdir(parents=True, exist_ok=False)
    pins = lab.stage(upstream, out)
    overlay(out / "ws/blood_net", pins, reference)
    roots = lab.prepare(rt, out)
    inputs = ["_start.ll", "ether.ll", "trap.ll", "moves.ll", "globals.ll", "target.ll", "air.ll"]
    port.emit(out, ref, roots, pins, inputs, captured, "RV32 frame lab: transaction-bound DHCP candidate")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("blood_esp", type=Path)
    p.add_argument("tag")
    a = p.parse_args()
    build(a.blood_esp.resolve(), a.tag)
