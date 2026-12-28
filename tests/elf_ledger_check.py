"""Independent raw-ELF coverage checks and in-memory mutations for First Light."""
import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from struct import unpack_from
import sys

from elftools.elf.elffile import ELFFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tooling"))
import elf_ledger as ledger


def demand(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def rx(raw):
    """Use the ELF32 header and program records, independent of section parsing."""
    demand(raw[:6] == b"\x7fELF\x01\x01" and unpack_from("<HH", raw, 16) == (2, 243), "not RV32")
    phoff = unpack_from("<I", raw, 28)[0]
    step, count = unpack_from("<HH", raw, 42)
    demand(step == 32, "program record size")
    for i in range(count):
        kind, pos, address, physical, file_n, mem_n, flags, _ = unpack_from("<8I", raw, phoff + step*i)
        if kind == 1 and flags & 1:
            demand(physical == address and file_n == mem_n and pos + file_n <= len(raw), "load fields")
            yield pos, address, file_n


def confirm(row, raw):
    demand(sha256(raw).hexdigest() == row["elf_sha256"], "ELF identity")
    spans = iter(row["ranges"])
    totals = Counter(dict.fromkeys(ledger.KINDS, 0))
    for pos, start, length in rx(raw):
        seen = 0
        while seen < length:
            address, size, source = next(spans)
            demand(0 < size <= length - seen and int(address, 16) == start + seen, "gap or overlap")
            demand(source in totals, "unknown category")
            if source == "alignment":
                demand(raw[pos+seen:pos+seen+size] == bytes(size), "nonzero fill")
            else:
                # Count each actual RVC or uncompressed instruction. No range
                # may subdivide an instruction, even if its total looks right.
                i = 0
                while i < size:
                    inst = unpack_from("<H", raw, pos + seen + i)[0]
                    demand(inst and inst & 31 != 31, "non-code or long instruction")
                    i += 4 if inst & 3 == 3 else 2
                demand(i == size, "partial instruction")
            totals[source] += size
            seen += size
    demand(next(spans, None) is None and dict(totals) == row["bytes"] and
           sum(totals.values()) == row["rx"], "sum does not match executable span")


def controls(folder):
    manifest = json.loads((folder / "provenance.json").read_text())
    files = {k: (folder / k).read_bytes() for k in manifest["sha256"]}
    raw = files["supervised.elf"]
    (pos, base, size), = rx(raw)

    def refuse(reason, run):
        try:
            run()
        except ValueError as exc:
            demand(str(exc) == reason, f"expected {reason}, received {exc}")
        else:
            raise RuntimeError("accepted fault: " + reason)

    def classify(**changes):
        return ledger.attribute("supervised", {**files, **changes}, ["machine.o"])

    good = classify()
    gap, = (int(start, 16) - base for start, _, kind in good["ranges"] if kind == "alignment")
    changed = bytearray(raw)
    changed[pos + gap] = 1
    refuse("non-alignment gap", lambda: classify(**{"supervised.elf": bytes(changed)}))
    changed = bytearray(raw)
    changed[pos] ^= 1
    refuse("input section bytes changed", lambda: classify(**{"supervised.elf": bytes(changed)}))
    for offset in (12, 13, 17, 36, 38):
        # Target materialization and relocated JAL. Reject opcode, register
        # and immediate changes just as strictly as non-relocated words.
        altered = bytearray(raw)
        altered[pos + offset] ^= 1
        refuse("input section bytes changed", lambda: classify(**{"supervised.elf": bytes(altered)}))
    refuse("unexpected linker input", lambda: ledger.attribute(
        "supervised", files, ["machine.o", "extra.a"]))
    mapping = files["supervised.map"].replace(b"machine.o:(.text.start)", b"unknown.o:(.text.start)")
    refuse("unknown or repeated contribution", lambda: classify(**{"supervised.map": mapping}))
    for before, after, why in [(b"40800000:", b"omitted:", "missing instruction"),
                               (b"30047073", b"30047072", "instruction bytes or width"),
                               (b"0x4080002a", b"0x40800009", "bad direct destination"),
                               (b"csrci", b"other", "inline/IR disagreement")]:
        listing = files["disassembly.txt"].replace(before, after, 1)
        refuse(why, lambda: classify(**{"disassembly.txt": listing}))
    ir = files["esp_app_main.ll"].replace(b"@esp_app_main(", b"@different(")
    refuse("untraced optimized function", lambda: classify(**{"esp_app_main.ll": ir}))
    pair = {base: (bytes.fromhex("97000000"), "auipc", ""),
            base + 4: (bytes.fromhex("e7802000"), "jalr", "")}
    refuse("not a function target", lambda: ledger.transfers({base}, pair))
    refuse("indirect transfer", lambda: ledger.transfers({base}, {base+4: pair[base+4]}))
    book = ledger.Ledger(ELFFile(BytesIO(raw)))
    book.assign(base, size - 1, "unknown")
    refuse("double attribution", lambda: book.assign(base, 1, "blood_root"))
    refuse("outside executable bytes", lambda: book.assign(base + size, 1, "glue"))
    refuse("incomplete attribution", book.finish)
    book.assign(base + size - 1, 1, "unknown")
    demand(book.finish()["bytes"]["unknown"] == size, "unknown bytes mislabeled")


def verify(tag):
    demand(re.fullmatch(r"[a-z0-9]+", tag), "bad input tag")
    rows = json.loads(ledger.REPORT.read_text())["images"]
    targets = [(root, v) for root, variants in ledger.MODES.items() for v in variants]
    demand([r["variant"] for r in rows] == [v for _, v in targets], "variant coverage")
    for row, (root, mode) in zip(rows, targets, strict=True):
        folder = ledger.ROOT / ".local" / f"{root}-{tag}-{mode}"
        confirm(row, (folder / (root + ".elf")).read_bytes())
    controls(ledger.ROOT / ".local" / f"supervised-{tag}-session")
    print(f"{len(rows)} raw ELF spans accounted for; 19 attribution faults refused.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    verify(parser.parse_args().tag)
