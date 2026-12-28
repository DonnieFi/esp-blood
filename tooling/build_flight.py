"""Build the fixed high-SRAM Flight loader only. No image or hardware I/O."""
import argparse
import importlib.util
from io import BytesIO
import json
from pathlib import Path
import re
from zlib import crc32

from elftools.elf.elffile import ELFFile

from elf_ledger import ROOT, digest, require

SOURCE = ROOT / "firmware/flight"
APPLICATION = ROOT / "docs/firstlight/duet-confirmed.json"
APP = "7b08744233949eeda4e8098653706bf4c3b96a8a68ddbc0812b42433165f2aa8"


def payload(folder):
    pin = APPLICATION.read_bytes()
    require(pin == (folder / "provenance.json").read_bytes(), "build the confirmed Duet profile first")
    proof = json.loads(pin)
    for base, field in ((ROOT, "inputs"), (folder, "sha256")):
        require(all(digest((base / k).read_bytes()) == h for k, h in proof[field].items()),
                "changed Duet " + field)
    data = (folder / "duet.elf").read_bytes()
    require(digest(data) == APP, "wrong Duet ELF")
    elf = ELFFile(BytesIO(data))
    loads = list(elf.iter_segments(type="PT_LOAD"))
    require(elf["e_entry"] == 0x40800000 and [
        (s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_filesz"], s["p_memsz"])
        for s in loads] == [
            (0x40800000, 0x40800000, 5, 25108, 25108),
            (0x4080c000, 0x4080c000, 4, 14, 14),
            (0x40810000, 0x40810000, 6, 0, 0x42000),
        ], "wrong Duet memory map")
    raw = loads[0].data() + loads[1].data() + bytes(2)
    require(len(raw) == 25124 and crc32(raw) == 0x0b38dc38, "unexpected payload")
    return raw


def build(upstream, tag):
    require(re.fullmatch("[a-z0-9]+", tag), "expected a fresh lowercase alphanumeric tag")
    out = ROOT / ".local" / ("flight-" + tag)
    raw = payload(ROOT / ".local" / ("duet-confirmed-" + tag))
    require(not out.is_symlink() and not out.exists(), "use a fresh output tag")
    # A private compiler instance uses the passive relay's exact lowering
    # and target flags with this package and linker script.
    spec = importlib.util.spec_from_file_location("fixed_flight", ROOT / "tooling/build_relay.py")
    compiler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(compiler)
    previous = compiler.SOURCE / "ram.ld"
    require(compiler.LINK.count(previous) == 1, "linker flags changed")
    compiler.SOURCE = SOURCE
    compiler.LINK[compiler.LINK.index(previous)] = SOURCE / "ram.ld"
    compiler.build(upstream.resolve(), out)
    path = out / "provenance.json"
    proof = json.loads(path.read_bytes())
    proof["scope"] = "Flight loader for the two-section Duet self-test; offline only"
    proof["inputs"].update({str(p.relative_to(ROOT)): digest(p.read_bytes())
                            for p in (APPLICATION, Path(__file__).resolve())})
    proof["target"] = {"duet_elf": APP, "padded_payload": digest(raw)}
    (out / "flight.json").write_text(json.dumps(proof, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("tag")
    args = parser.parse_args()
    build(args.blood_esp, args.tag)
