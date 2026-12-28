"""Fixed second SRAM relay: only the reviewed one-shot application. No image output."""
import argparse
from contextlib import redirect_stdout
import importlib.util
from io import BytesIO
import json
from pathlib import Path
import sys
from zlib import crc32

from elftools.elf.elffile import ELFFile

import build_beacon
from elf_ledger import ROOT, digest, require
from relay_ledger import BASE, NEXT, OUTPUTS, attribute, replay

RECORD = ROOT / "docs/firstlight/beacon-relay.json"
TEMPLATE = ROOT / "firmware/relay"
STAGE = ROOT / "tooling/build_relay.py"
APP = "d001a7a9ffc12127e7c88aa9dac24a97cc57d08121f9573a2927505bee1a4211"
PADDED = "5aca085d434a4b4ca7d2b080d24806d7fb813f1169312a7fcfc0ca11abfa7ff6"


def sources():
    """Derive an isolated package from the immutable passive relay, not user values."""
    package = {p.name: p.read_bytes() for p in TEMPLATE.iterdir() if p.is_file()}
    require(package.keys() == {"package.blood", "main.blood", "reset.blood", "ram.ld"},
            "unexpected relay template")
    code = package["main.blood"]
    for old, new in ((b"One passive program", b"One reset report"),
                     (b"SPAN: u32 = 1296", b"SPAN: u32 = 784"),
                     (b"0x3453_021d", b"0x956e_9f5f"),
                     (b"HEADER + 16) != 1294", b"HEADER + 16) != 782"),
                     (b"324 little-endian", b"196 little-endian")):
        require(code.count(old) == 1, "passive template drift")
        code = code.replace(old, new)
    return {**package, "main.blood": code}


def payload(tag):
    data = build_beacon.verified(tag).read_bytes()
    require(digest(data) == APP, "unapproved application")
    elf = ELFFile(BytesIO(data))
    code, stack = elf.iter_segments(type="PT_LOAD")
    require(elf["e_entry"] == code["p_vaddr"] == code["p_paddr"] == NEXT and
            code["p_memsz"] == code["p_filesz"] == 782 and code["p_flags"] == 5 and
            stack["p_vaddr"] == NEXT + 0xc000 and stack["p_filesz"] == 0 and
            stack["p_memsz"] == 16384 and stack["p_flags"] == 6, "beacon geometry")
    padded = code.data() + bytes(2)
    require(len(padded) == 784 and crc32(padded) == 0x956e9f5f and digest(padded) == PADDED,
            "beacon contents")
    return padded


def build(upstream, root):
    root.mkdir(parents=True, exist_ok=False)
    source = root / "source"
    source.mkdir()
    for name, data in sources().items():
        (source / name).write_bytes(data)
    # A fresh compiler module per run. Keep the linker on the original ram.ld.
    spec = importlib.util.spec_from_file_location("fixed_stage", STAGE)
    compiler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(compiler)
    compiler.SOURCE = source
    with redirect_stdout(sys.stderr):
        compiler.build(upstream.resolve(), root / "loader")


def inputs(root, proof):
    """Validate raw build paths and bytes before normalizing the fresh directory name."""
    source = root / "source"
    package = sources()
    for name, data in package.items():
        p = source / name
        require(p.resolve() == p and p.read_bytes() == data, "staged source drift")
    machine = ROOT / "firmware/firstlight-machine"
    common = [*sorted(machine.glob("*.blood")), machine / "target.ll",
              ROOT / "firmware/supervised/control.ll", ROOT / "tooling/build-firstlight.py",
              ROOT / "tooling/build-standalone.py", STAGE]

    def hashes(paths):
        return {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in paths}

    require(proof["inputs"] == hashes([*common, *(source / n for n in package)]),
            "compiler source inventory")
    original = hashes([*common, *(TEMPLATE / n for n in package), Path(__file__).resolve(),
                       Path(build_beacon.__file__).resolve(), build_beacon.RECORD])
    generated = {name: digest(data) for name, data in package.items()}
    return {**proof, "inputs": original, "generated": generated}


def inspect(tag, upstream=None):
    padded = payload(tag)  # also checks the tag
    root = ROOT / ".local" / ("beacon-relay-" + tag)
    if upstream is not None:
        build(upstream, root)
    folder = root / "loader"
    proof = inputs(root, json.loads((folder / "provenance.json").read_bytes()))
    files = {name: (folder / name).read_bytes() for name in OUTPUTS}
    require(proof["link_trace"] == ["machine.o"] and proof["sha256"] ==
            {name: digest(data) for name, data in files.items()}, "relay outputs")
    replay(folder, files)
    return {"variant": "beacon-relay", "entry": hex(BASE), "payload_elf_sha256": APP,
            "padded_sha256": digest(padded), "elf_sha256": digest(files["relay.elf"]),
            "manifest_sha256": digest(json.dumps(proof, sort_keys=True).encode()),
            "generated": proof["generated"], **attribute(files)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("--build", type=Path, metavar="BLOOD_ESP")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = json.dumps(inspect(args.tag, args.build), indent=2) + "\n"
    if args.check:
        require(report == RECORD.read_text(), "unrecognized beacon relay")
        print("Matched fixed one-shot relay, approved application and byte ledger.")
    else:
        print(report, end="")
