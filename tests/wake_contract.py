"""Independent differential checks against the pre-response station."""
from hashlib import sha256
import json
from pathlib import Path
from subprocess import check_output
import sys

from air_queue import boundaries, cold, counters, damaged, ring, tx
from air_rv32 import ROOT, check, direct
from airnet_rv32 import ASK, Run, Slot, lease, request
from lease_contract import LeaseImage
from wake_rv32 import Synchronous, WakeImage


def compare(reference, candidate):
    base, image = LeaseImage(reference), WakeImage(candidate)
    old, new = [json.loads((p / "provenance.json").read_text()) for p in (reference, candidate)]
    for name in ("blood", "blood-esp", "tools", "retarget_sha256", "link_trace", "roots", "upstream"):
        check(old[name] == new[name], "different " + name)
    for name in ("_start.ll", "air.ll", "moves.ll", "ram.ld", "target.ll", "trap.ll", "globals.ll"):
        check(old["sha256"][name] == new["sha256"][name], "changed " + name)
    check(new["inputs"].items() >= old["inputs"].items() and
          new["inputs"].keys() - old["inputs"].keys() == {"tooling/build_wake.py",
          "docs/firstlight/lease.json", "runtime/wake/main.blood.patch"}, "unexpected inputs")
    for key, digest in old["upstream"].items():
        if key.startswith("net/"):
            name = key[4:]
            target = old["upstream"].get("candidate/"+name, digest)
            for folder in (reference, candidate):
                check(sha256((folder / "ws" / name).read_bytes()).hexdigest() == target,
                      "different staged stack source")
    for path in ("workspace.blood", "ether/package.blood"):
        check((reference / "ws" / path).read_bytes() == (candidate / "ws" / path).read_bytes(),
              "package change")
    main = "ws/ether/main.blood"
    patch = ROOT / "runtime/wake/main.blood.patch"
    restored = check_output(["patch", "--quiet", "--batch", "-R", "--fuzz=0", "--posix",
                             "--reject-file=-", "--output=-", candidate / main], input=patch.read_bytes())
    check(restored == (reference / main).read_bytes() != (candidate / main).read_bytes(), "patch reversal")
    for test in (direct, cold, boundaries, ring, tx, counters, damaged):
        test(image)
    for fill in (0xa5, 0x5a):
        turns = [*lease(), Slot(21, request()), Slot(22, ASK)]
        live = Synchronous(image, turns).run(fill, True).complete()
        before = Run(base, turns).run(fill, True)
        for name in ("attempts", "staged", "reports", "calls", "reads", "sessions",
                     "receipts", "retained", "releases", "ingress", "clocks", "polls"):
            check(getattr(before, name) == getattr(live, name), "changed " + name)
        for fault in ("silent", "drop", 2):
            refused = Synchronous(image, turns, fail_at=1, fault=fault).run(fill, True, 2).complete()
            check(not refused.attempts and not refused.ingress and not refused.staged,
                  "work after lost publication")
    print("PASS reversible staged source, unchanged stack, ABI, queue and live turns; six early refusals")


if __name__ == "__main__":
    compare(*map(Path, sys.argv[1:]))
