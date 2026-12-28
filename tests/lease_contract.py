"""Tie the two staged Blood changes to the unchanged offline-frame control."""
from hashlib import sha256
import json
from pathlib import Path
from subprocess import check_output
import sys

from air_rv32 import AirImage, ROOT, check, direct
from air_queue import boundaries, cold, counters, damaged, ring, tx
from airnet_contract import contract
from airnet_rv32 import smoke


class LeaseImage(AirImage):
    def __init__(self, out):
        super().__init__(out, "lease")
        parts = sorted(p.name for p in out.glob("part-*.ll"))
        check(parts == [f"part-{i}.ll" for i in range(4)], "user shards")
        check(check_output(["llvm-link", *parts, "-S", "-o", "-"], cwd=out) == (out / "ether.ll").read_bytes(),
              "lease shard replay")
        self.poll, = [v for k, v in self.sym.items() if ".NetStack.poll_" in k]


def verify(control, candidate):
    contract(control)
    image = LeaseImage(candidate)
    old, new = [json.loads((p / "provenance.json").read_text()) for p in (control, candidate)]
    for name in ("blood", "blood-esp", "tools", "retarget_sha256", "link_trace", "roots"):
        check(old[name] == new[name], "different " + name)
    for name in ("_start.ll", "air.ll", "moves.ll", "ram.ld", "target.ll", "trap.ll", "globals.ll"):
        check(old["sha256"][name] == new["sha256"][name], "changed " + name)
    check(new["inputs"].items() >= old["inputs"].items() and
          new["inputs"].keys() - old["inputs"].keys() == {"tooling/build_lease.py",
          "docs/firstlight/airnet.json", "runtime/lease/dhcp.blood.patch",
          "runtime/lease/stack.blood.patch", "runtime/lease/LICENSE.blood-esp"}, "candidate inputs")
    changed = {"blood_net/dhcp.blood", "blood_net/stack.blood"}
    check(new["upstream"].items() >= old["upstream"].items() and
          new["upstream"].keys() - old["upstream"].keys() == {"candidate/"+p for p in changed},
          "origin pins")
    for key in old["upstream"]:
        if not key.startswith("net/"):
            continue
        name = key[4:]
        a, b = [(d / "ws" / name).read_bytes() for d in (control, candidate)]
        check((a != b) == (name in changed), "unexpected delta")
        if name in changed:
            check(sha256(b).hexdigest() == new["upstream"]["candidate/"+name], "replacement digest")
            # Undo in stdout only: no modification of either source tree.
            patch = ROOT / "runtime/lease" / (Path(name).name + ".patch")
            restored = check_output(["patch", "--quiet", "--batch", "-R", "--fuzz=0", "--posix",
                                     "--reject-file=-", "--output=-", candidate / "ws" / name],
                                    input=patch.read_bytes())
            check(restored == a, "patch does not return to exact reference")
    for path in ("workspace.blood", "ether/package.blood", "ether/main.blood"):
        check((control / "ws" / path).read_bytes() == (candidate / "ws" / path).read_bytes(), "application drift")
    for test in (direct, cold, boundaries, ring, tx, counters, damaged):
        test(image)
    smoke(image)
    print("PASS exactly two reversible staged deltas; same ABI, startup, wire app and queue behavior")


if __name__ == "__main__":
    verify(*(Path(p) for p in sys.argv[1:]))
