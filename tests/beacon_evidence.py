"""Refuse the wrong partner or evidence, without mutating any build directory."""
from io import BytesIO
import json
from pathlib import Path
import sys

from elftools.elf.elffile import ELFFile

from beacon_stage import Pair
from firstlight_rv32 import Rejected, check

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tooling"))
from build_beacon_relay import OUTPUTS, RECORD, ROOT, attribute, inputs, inspect  # noqa: E402


def verify(tag):
    check(inspect(tag) == json.loads(RECORD.read_bytes()), "beacon proof mismatch")
    root = ROOT / ".local" / ("beacon-relay-" + tag)
    folder = root / "loader"
    stage = folder / "relay.elf"
    app = ROOT / ".local" / ("supervised-beacon-" + tag) / "supervised.elf"

    def reject(exc_type, reason, action, *args):
        try:
            action(*args)
        except exc_type as exc:
            check(str(exc) == reason, "unexpected negative control: " + str(exc))
        else:
            raise AssertionError("missed " + reason)

    for partner in ((stage, stage), (app, stage), (app, app)):
        reject(Rejected, "wrong relay pair", Pair, *partner)
    proof = json.loads((folder / "provenance.json").read_bytes())
    original = proof["inputs"]
    for name in ("source/main.blood", "source/ram.ld", "tooling/build_relay.py"):
        key, = [k for k in original if k.endswith(name)]
        dropped = {k: v for k, v in original.items() if k != key}
        reject(ValueError, "compiler source inventory", inputs, root, {**proof, "inputs": dropped})

    files = {name: (folder / name).read_bytes() for name in OUTPUTS}
    for name, section, offset in (("machine.o", ".flash.text", 0),
                                  ("relay.elf", ".text", 0x144)):
        changed = bytearray(files[name])
        start = ELFFile(BytesIO(changed)).get_section_by_name(section)["sh_offset"]
        changed[start + offset] ^= 1
        reject(ValueError, "relocation replay", attribute, {**files, name: bytes(changed)})
    for name, old, new, reason in [
            ("relay.map", b"machine.o:", b"other.o:", "link contributions"),
            ("disassembly.txt", b"30047073", b"30047077", "bad instruction encoding")]:
        check(old in files[name], "missing mutation site")
        reject(ValueError, reason, attribute, {**files, name: files[name].replace(old, new, 1)})
    check(Pair(stage, app).count == 196, "paired input no longer accepted")
    print("Three wrong pairs, three missing inputs and four altered link records refused.")


if __name__ == "__main__":
    verify(sys.argv[1])
