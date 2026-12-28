"""Exercise new ELF containers with the original, unmodified ROM and packet oracles."""
import json
import sys
from pathlib import Path
from struct import pack
from types import SimpleNamespace
from zlib import crc32

import rom_flight
from duet_contract import ROOT, check
from elftools.elf.elffile import ELFFile
from firstlight_rv32 import Image
from flight_contract import APP, RO
from supervised_cpu import early

sys.path.insert(0, str(ROOT / "tooling"))
from c6_ledger import RECORD, inspect


def inputs(folder):
    check(json.loads(RECORD.read_bytes()) == inspect(folder), "C6 ledger drift")
    stage = Image(folder / "flight/relay.elf")
    early(stage)
    with (folder / "duet/duet.elf").open("rb") as stream:
        elf = ELFFile(stream)
        text, ro, empty = (s.data() for s in elf.iter_segments(type="PT_LOAD"))
        check(not empty, "working memory unexpectedly initialized")
        sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    poll, = (v for k, v in sym.items() if ".NetStack.poll_" in k)
    app = SimpleNamespace(text=text, ro=ro, sym=sym, poll=poll)
    payload = text + ro + bytes(2)
    header = pack("<4s11I", b"DUL1", 48, APP, 2, APP, len(text), RO, len(ro),
                  len(payload), crc32(payload), 0, 0)
    return SimpleNamespace(app=app, stage=stage, text=stage.loads[0][3],
                           payload=payload, header=header, block=header+payload)


if __name__ == "__main__":
    rom_flight.exercise(Path(sys.argv[1]), inputs(Path(sys.argv[2])))
