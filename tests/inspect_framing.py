"""Offline cross-check: pinned SDK build artifacts and a temporary empty flash model."""
import argparse
import json
import subprocess
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import esptool
from app_frame import ROOT, built
from firstlight_rv32 import check
from loader_reference import verify as loader_check

REA = "322824cfdf4614285091d56943686a63168a056d"


def verify_layout(elf, sdk, rea, raw):
    loader_check(sdk, elf)
    project = json.loads((sdk / "bootloader/project_description.json").read_text())
    check(project["project_version"] == "v5.5.7" and project["target"] == "esp32c6",
          "unexpected SDK description")
    # loader_check already pins both files to their saved build digests.
    loader = (sdk / "bootloader/bootloader.bin").read_bytes()
    table = (sdk / "partition_table/partition-table.bin").read_bytes()
    check(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=rea, text=True).strip()
          == REA, "unexpected REA version")
    check(not subprocess.check_output(["git", "status", "--porcelain"], cwd=rea),
          "dirty REA worktree")
    esptool.image_info(raw, chip="esp32c6")
    flash = bytearray(b"\xff") * (4 * 1024 * 1024)
    for offset, content in ((0, loader), (0x8000, table), (0x10000, raw)):
        flash[offset:offset + len(content)] = content
    check(len(flash) == 4194304 and len(raw) <= 1536000
          and flash[0x9000:0x10000] == b"\xff" * 0x7000
          and flash[0x10000 + len(raw):] == b"\xff" * (0x3F0000 - len(raw)),
          "unexpected bytes outside synthetic layout")
    with TemporaryDirectory(dir=ROOT / ".local") as tmp:
        path = Path(tmp) / "synthetic.bin"
        path.write_bytes(flash)
        evidence = json.loads(subprocess.check_output(
            ["node", "scripts/rea.mjs", "inspect-artifact", path, "--format", "json"],
            cwd=rea, timeout=45))
    check(evidence["subject"]["identity"]["sha256"] == sha256(flash).hexdigest(), "REA input")
    report = evidence["normalized_result"]
    check(not report["contradictions"], "REA contradiction")
    step = report["substeps"][0]
    check(step["status"] == "completed", "no flash graph")
    graph = step["evidence"]["normalized_result"]
    check(not graph["integrity_contradictions"], "layout contradictions")
    app, = (n for n in graph["nodes"] if n["format"] == "esp-image" and n["size"] == 1536000)
    check(app["sha256"] == sha256(raw.ljust(1536000, b"\xff")).hexdigest(), "wrong slot bytes")
    slot, = (o for o in graph["occurrences"] if o["artifact_id"] == app["artifact_id"])
    meta = slot["format_metadata"]
    check(slot["source_location"] == {"offset": 0x10000, "length": 1536000}
          and slot["hash_status"] == "verified" and meta["subtype_name"] == "factory"
          and meta["flash_address"] == 0x10000 and meta["written_end"] == len(raw)
          and not meta["encrypted"], "wrong factory location or extent")
    print("REA synthetic layout:", evidence["evidence_id"], "app SHA-256:", sha256(raw).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    parser.add_argument("sdk_build", type=Path)
    parser.add_argument("rea", type=Path)
    args = parser.parse_args()
    verify_layout(args.elf, args.sdk_build, args.rea, built(args.elf)[1])
