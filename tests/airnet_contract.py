"""Check that the large image really composes the reviewed adapter and the pinned stack."""
from hashlib import sha256
import json
from pathlib import Path
import sys

from airnet_rv32 import StackImage, check
from air_queue import boundaries, cold, counters, damaged, ring, tx
from air_rv32 import ROOT, direct


def contract(out):
    def pin(name):
        return json.loads((ROOT / "docs/firstlight" / (name + ".json")).read_text())

    small, station, app = pin("air"), pin("station"), pin("airnet")
    image = StackImage(out)
    for key in ("blood", "blood-esp", "tools", "retarget_sha256", "link_trace"):
        check(small[key] == station[key] == app[key], "different " + key)
    for key in ("_start.ll", "air.ll", "moves.ll", "ram.ld", "target.ll", "trap.ll"):
        check(small["sha256"][key] == app["sha256"][key], "different " + key)
    check(small["roots"].keys() == app["roots"].keys() and
          [k for k in app["roots"] if small["roots"][k] != app["roots"][k]] == ["esp_app_main"],
          "non-app root drift")
    check(app["inputs"].items() >= small["inputs"].items() | station["inputs"].items(), "missing input")
    check(app["inputs"].keys() - (small["inputs"].keys() | station["inputs"].keys()) == {
          "runtime/airnet/main.blood", "runtime/airnet/package.blood", "tooling/build_airnet.py"}, "extra input")
    check(app["upstream"] == {**small["upstream"], **station["upstream"]}, "upstream drift")
    ws = out / "ws"
    for path, sha in station["upstream"].items():
        check(sha256((ws / path.removeprefix("net/")).read_bytes()).hexdigest() == sha, "staged " + path)
    check((ws / "workspace.blood").read_bytes() == (ROOT / "runtime/ether/workspace.blood").read_bytes(),
          "workspace drift")
    appdir = ROOT / "runtime/airnet"
    check((ws / "ether/package.blood").read_bytes() == (appdir / "package.blood").read_bytes(),
          "package drift")
    template = (appdir / "main.blood").read_text()
    before, after = template.split("// @station-helpers")
    staged = (ws / "ether/main.blood").read_text()
    check(staged.startswith(before) and staged.endswith(after), "station envelope")
    shared = staged[len(before):-len(after)]
    original = (ROOT / "runtime/station/client.blood").read_text()
    check(original.count(shared) == 1 and shared.count("priv fn ") == 3 and
          all("priv fn "+name+"(" in shared for name in ("expired", "address", "respond")), "station helpers")
    for test in (direct, cold, boundaries, ring, tx, counters, damaged):
        test(image)
    print("PASS original frame-port ABI and queue checks on the integrated ELF; exact shared roots and stack")


if __name__ == "__main__":
    contract(Path(sys.argv[1]))
