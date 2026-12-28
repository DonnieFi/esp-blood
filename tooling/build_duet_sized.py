"""Rebuild only the scheduled frame contract against a clean, pinned Duet control."""
import argparse
import json
from pathlib import Path
import re
from subprocess import check_output

import build_duet as lab
from build_airnet import application
from build_duet import ROOT, SOURCE, base, check, digest, duet_ledger

CONTROL = ROOT / "docs/firstlight/duet.json"
PATCH = SOURCE / "extent.blood.patch"
BEFORE = "7504f373d89a65d7a20713c20028a76e26096d6742a840db73caabd58b32c505"
AFTER = "25e9fdfc11a6496c1a332405796c55540b9a70973285e6d4c552c96488cc9efd"


def stage(control, out, doc):
    # Reuse only verified sources, unchanged IR inputs and the link specification.
    def copy(name, expected):
        origin = control / name
        dest = out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(origin.read_bytes())
        check(digest(dest) == expected, "staging drift: " + name)

    for name in ("source/reset.blood", "ram.ld", "_start.ll", "trap.ll", "moves.ll", "target.ll"):
        copy(name, doc["sha256"][name])
    for path, pin in doc["upstream"].items():
        name = Path(path).name
        copy("ws/blood_net/" + name, doc["lease_overlay"].get(name, pin))
    copy("ws/workspace.blood", doc["inputs"]["runtime/ether/workspace.blood"])
    copy("ws/ether/package.blood", doc["inputs"]["runtime/duet/package.blood"])
    check(digest(SOURCE / "main.blood") == doc["inputs"]["runtime/duet/main.blood"] == BEFORE, "base")
    dest = out / "ws/ether/main.blood"
    patch = PATCH.read_bytes()
    check(patch.startswith(b"--- a/main.blood\n+++ b/main.blood\n") and patch.count(b"+++ ") == 1,
          "patch target")
    dest.write_bytes(check_output(["patch", "--batch", "--forward", "--quiet", "--posix", "--fuzz=0",
                                   "--reject-file=-", "--output=-", SOURCE / "main.blood"], input=patch))
    check(digest(dest) == AFTER, "different extent policy")


def build(upstream, tag):
    check(re.fullmatch("[a-z0-9]+", tag), "fresh lowercase alphanumeric tag required")
    control = ROOT / ".local" / ("duet-" + tag)
    out = ROOT / ".local" / ("duet-sized-" + tag)
    check((control / "provenance.json").read_bytes() == CONTROL.read_bytes(), "build matching Duet first")
    doc = json.loads(CONTROL.read_text())
    for folder, names in ((ROOT, doc["inputs"]), (control, doc["sha256"])):
        check(all(digest(folder / k) == h for k, h in names.items()), "reference drift")
    extras = {str(p.relative_to(ROOT)): digest(p) for p in (CONTROL, PATCH, Path(__file__).resolve())}
    check(lab.run("blood", "--version") == doc["blood"] and
          all(value in lab.run(tool, "--version").splitlines() for tool, value in doc["tools"].items()),
          "tool version")
    rt = base["load_retarget"](upstream)
    out.mkdir(parents=True, exist_ok=False)
    stage(control, out, doc)
    doc["roots"]["esp_app_main"] = application(rt, out)
    lab.compile_all(out)
    doc["scope"] = "Duet with fixed byte counts checked by each peer; no hardware or radio"
    doc["inputs"].update(extras)
    doc["ledger"] = duet_ledger.inspect(out)
    names = [*lab.IR, "source/reset.blood", "ws/ether/main.blood", "ram.ld", "linked.bc", "machine.ll",
             "machine.o", "symbols.txt", "duet.map", "disassembly.txt", "duet.elf"]
    names.extend(p.name for p in sorted(out.glob("part-*.ll")))
    doc["sha256"] = {p: digest(out / p) for p in names}
    check(all(digest(ROOT / k) == h for k, h in doc["inputs"].items()), "source changed")
    (out / "provenance.json").write_text(json.dumps(doc, indent=2)+"\n")
    print(doc["sha256"]["duet.elf"], doc["ledger"]["rx"], doc["ledger"]["bytes"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("blood_esp", type=Path)
    p.add_argument("tag")
    a = p.parse_args()
    build(a.blood_esp.resolve(), a.tag)
