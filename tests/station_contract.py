"""Connect the raw baseline and station artifacts to their separate manifests."""
from hashlib import sha256
import json
from pathlib import Path
import sys

from frame_rv32 import Image, check
from network_contract import ROOT, inspect, memory, mutations, verify


def verify_station(net, station):
    verify(net)
    old = json.loads((net / "provenance.json").read_text())
    new = json.loads((station / "provenance.json").read_text())
    check(new == json.loads((ROOT / "docs/firstlight/station.json").read_text()), "station proof")
    for field in ("blood", "blood-esp", "tools", "upstream", "retarget_sha256", "link_trace"):
        check(new[field] == old[field], f"different {field}")
    for field in ("_start", "trap", "memcpy", "memset"):
        check(old["roots"][field] == new["roots"][field], f"different {field}")
    check(new["roots"]["esp_app_main"].startswith("@blood$ether_ether.client.main$"), "station entry")
    check(new["inputs"].items() >= old["inputs"].items() and
          new["inputs"].keys() - old["inputs"].keys() == {"runtime/station/client.blood"}, "extra source")
    for path, sha in new["inputs"].items():
        check(sha256((ROOT / path).read_bytes()).hexdigest() == sha, path)
    for path, sha in new["sha256"].items():
        check(sha256((station / path).read_bytes()).hexdigest() == sha, path)
    for path, sha in new["upstream"].items():
        staged = station / "ws" / path.removeprefix("net/")
        check(sha256(staged.read_bytes()).hexdigest() == sha, path)
    check((station / "ws/ether/client.blood").read_bytes() == (ROOT / "runtime/station/client.blood").read_bytes(),
          "staged client")
    check(inspect(station) == new["ledger"], "station ledger")
    mutations(station)
    image = Image(station / "net.elf")
    for n in (0, 5, 17, 257, 1536, 4096):
        memory(image, n, 0x5eadbe81)
    print("PASS same pinned stack, distinct station, checked ledger and ILP32 ABI")


if __name__ == "__main__":
    verify_station(Path(sys.argv[1]), Path(sys.argv[2]))
