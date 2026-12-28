"""Execute the new Blood builds; do not relax the older probes' ELF pins."""
import json
import sys
from hashlib import sha256
from pathlib import Path
from struct import pack
from types import SimpleNamespace
from zlib import crc32

import direct_owned as owned
import rom_flight
import supervised_clock
import supervised_cpu
import supervised_pace
import supervised_pins
import supervised_session
import supervised_tx
import supervised_watch
from c6_services_rv32 import services
from direct_capsule import load
from duet_contract import ROOT, check
from elftools.elf.elffile import ELFFile
from firstlight_rv32 import Image
from flight_contract import APP, RO

RECORD = ROOT / "docs/firstlight/c6-roots.json"


def pair(stage, network):
    """Recreate the two loads from the new ELF, not from a saved image."""
    stage = Image(stage)
    supervised_cpu.early(stage)
    with network.open("rb") as stream:
        elf = ELFFile(stream)
        text, ro, empty = (s.data() for s in elf.iter_segments(type="PT_LOAD"))
        check(not empty, "unexpected initialized workspace")
        sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    poll, = (v for k, v in sym.items() if ".NetStack.poll_" in k)
    app = SimpleNamespace(text=text, ro=ro, sym=sym, poll=poll)
    payload = text + ro + bytes(2)
    header = pack("<4s11I", b"DUL1", 48, APP, 2, APP, len(text), RO, len(ro),
                  len(payload), crc32(payload), 0, 0)
    return SimpleNamespace(app=app, stage=stage, text=stage.loads[0][3],
                           payload=payload, header=header, block=header+payload)


def conditional(path, pin):
    image, raw, _ = load(path, pin)
    supervised_cpu.early(image)
    check(sha256(raw).hexdigest() == "dc8c8c77728c83d72166410b77795c434917be888e9ef2ffa5ea9aded2857372",
          "changed owned capsule")
    for selector in range(4):
        for state in (owned.COLD, owned.WARM):
            routes = (owned.OFF if selector & 1 else owned.RESET,
                      owned.OFF if selector & 2 else owned.RESET)
            s = owned.Exercise(selector, state, routes=routes).play()
            r = owned.Run(image, s.finish(), selector).finish(0, (owned.DARK, owned.LIT, owned.DARK))
            w = r.rtc
            check((w.starts, w.initial, w.services) == (1, 1, 3) and
                  w.words[owned.LOCK] == 0 and w.words[owned.CFG] == owned.ACTIVE, "RTC history")
    print("Conditional startup: eight clear/colour/clear runs. Synthetic inactive RTC; no SDK or grant.", flush=True)


def exercise(rom, root, record):
    profiles = record["profiles"]
    files = {}
    for name, info in profiles.items():
        filename, = (k for k in info["sha256"] if k.endswith(".elf"))
        path = root / name / filename
        check(sha256(path.read_bytes()).hexdigest() == info["sha256"][filename], "unknown ELF: "+name)
        files[name] = path
    services(rom, files)
    for probe in (supervised_cpu, supervised_clock, supervised_watch, supervised_pins,
                  supervised_tx, supervised_pace, supervised_session):
        probe.verify(files[probe.__name__.removeprefix("supervised_")])
    conditional(files["owned"], profiles["owned"]["sha256"]["supervised.elf"])
    rom_flight.exercise(rom, pair(files["flight"], files["duet"]))


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), Path(sys.argv[2]), json.loads(RECORD.read_bytes()))
