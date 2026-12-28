"""Require real acceptance on each endpoint before the next turn. Simulator only."""
import argparse
import json
from pathlib import Path
import re
from subprocess import check_output

from build_duet import ROOT, SOURCE, base, check, compile_all, digest, duet_ledger, run
from build_duet_sized import AFTER, application, stage

REFERENCE = ROOT / "docs/firstlight/duet-sized.json"
PATCH = SOURCE / "tally.blood.patch"
CONFIRMED = "de97e6f56c1285169178cc1cf6705f62aa43b5f1b49b7fd8f76997a82e50d3bd"


def build(upstream, tag):
    check(re.fullmatch("[a-z0-9]+", tag), "fresh lowercase alphanumeric tag required")
    control = ROOT / ".local" / ("duet-" + tag)
    sized = ROOT / ".local" / ("duet-sized-" + tag)
    out = ROOT / ".local" / ("duet-confirmed-" + tag)
    check((sized / "provenance.json").read_bytes() == REFERENCE.read_bytes(), "build sized control first")
    doc = json.loads(REFERENCE.read_text())
    for folder, names in ((ROOT, doc["inputs"]), (sized, doc["sha256"])):
        check(all(digest(folder / k) == h for k, h in names.items()), "reference drift")
    check(run("blood", "--version") == doc["blood"] and
          all(value in run(tool, "--version").splitlines() for tool, value in doc["tools"].items()),
          "tool version")
    rt = base["load_retarget"](upstream)
    out.mkdir(parents=True, exist_ok=False)
    stage(control, out, doc)
    source = out / "ws/ether/main.blood"
    patch = PATCH.read_bytes()
    check(digest(source) == AFTER == doc["sha256"]["ws/ether/main.blood"]
          and patch.startswith(b"--- a/main.blood\n+++ b/main.blood\n") and patch.count(b"+++ ") == 1,
          "unexpected base or patch target")
    doc["inputs"].update({str(p.relative_to(ROOT)): digest(p)
                          for p in (REFERENCE, PATCH, Path(__file__).resolve())})
    source.write_bytes(check_output(["patch", "--batch", "--forward", "--quiet", "--posix", "--fuzz=0",
                                     "--reject-file=-", "--output=-", source], input=patch))
    check(digest(source) == CONFIRMED, "wrong tally policy")
    doc["roots"]["esp_app_main"] = application(rt, out)
    compile_all(out)
    doc["scope"] = "Duet with exact lengths and endpoint send tallies; offline only"
    doc["ledger"] = duet_ledger.inspect(out)
    check({p.name for p in out.glob("part-*.ll")} == {n for n in doc["sha256"] if n.startswith("part-")},
          "changed compiler shard set")
    doc["sha256"] = {name: digest(out / name) for name in doc["sha256"]}
    check(all(digest(ROOT / k) == h for k, h in doc["inputs"].items()), "source changed")
    (out / "provenance.json").write_text(json.dumps(doc, indent=2)+"\n")
    print(doc["sha256"]["duet.elf"], doc["ledger"]["rx"], doc["ledger"]["bytes"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("blood_esp", type=Path)
    p.add_argument("tag")
    a = p.parse_args()
    build(a.blood_esp.resolve(), a.tag)
