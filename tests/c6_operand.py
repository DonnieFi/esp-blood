"""Prove the CPU output follows changed Blood operands. Never execute the altered image."""
import json
import re
import sys
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tooling"))
import build_c6roots as roots
from elf_ledger import require


def listing(path):
    return {int(m[1], 16): (m[2], " ".join(m[3].split())) for m in
            re.finditer(r"^([0-9a-f]+):\s+([0-9a-f]{4,8})\s+(.+)$", path.read_text(), re.MULTILINE)}


def verify(upstream, clean):
    pin = json.loads(roots.old.PINS["flight"].read_bytes())
    plain = clean / "flight/disassembly.txt"
    require(roots.digest(plain) == pin["sha256"]["disassembly.txt"], "wrong control listing")
    rt = roots.base["load_retarget"](upstream)
    with TemporaryDirectory(dir=clean.parent) as scratch:
        folder = Path(scratch).resolve()
        boot = folder / "boot"
        copytree(roots.BOOT, boot)
        for path, edits in (
            ("entry/main.blood", (("1 << 3", "1 << 2"), ("Cpu.fence_instruction()", "Cpu.write(MIE, 0, 0)"))),
            ("layout/flight.blood", (("0x4086_0300", "0x4086_0400"), ("0x4086_c000", "0x4086_b000"))),
            ("trap/fault.blood", (("0x342", "0x340"), ("T0: u8 = 5", "T0: u8 = 28"))),
        ):
            target = boot / path
            target.write_text(roots.net["adapt"](target, *edits))
        roots.run("blood", "build", "c6target.main", "--release", "-o", folder / "c6target", cwd=roots.TARGET)
        (folder / "sram.ll").write_bytes((clean / "sram.ll").read_bytes())
        roots.prepare(rt, upstream, folder, "flight", {}, boot)
        try:
            roots.compile_one(folder, "flight", pin["sha256"])
        except RuntimeError as exc:
            require(str(exc) == "flight: changed disassembly.txt", "unrelated failure: "+str(exc))
        else:
            raise ValueError("changed source passed reference comparison")
        a, b = listing(plain), listing(folder / "flight/disassembly.txt")
        require(a.keys() == b.keys(), "instruction boundaries changed")
        delta = {pc: b[pc][1] for pc in a if a[pc] != b[pc]}
        require(delta == {
            0x40860000: "csrci mstatus, 0x4",
            0x40860008: "csrw mie, zero",
            0x40860010: "addi a0, a0, 0x400",
            0x40860020: "lui sp, 0x4086f",
            0x40860300: "csrr t3, mscratch",
        }, "unexpected source-to-instruction delta: "+str(delta))
    print("Blood mask, operation, vector, stack, CSR and register changed exactly five instructions; build rejected.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
