"""Build and execute the offline A/B store probe: python3 tests/store_rv32.py "$BE"."""
import argparse
import importlib.util
from pathlib import Path
from shutil import copyfile
import struct
from tempfile import TemporaryDirectory
import zlib

import unicorn as uc
from elftools.elf.elffile import ELFFile
from unicorn import riscv_const as rv

from runtime_rv32 import ROOT, check, machine

STORE = ROOT / "runtime/store"
PROBE = ROOT / "runtime/store-rv32"
SLOT = 16384


def build(upstream, out):
    spec = importlib.util.spec_from_file_location("lowering", ROOT / "tooling/build-firstlight.py")
    lowering = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lowering)
    lowering.ENTRY = "abstore.main"
    # Exact app.o imports; the probe has no MMIO.
    lowering.MMIO = {"memcpy", "__blood_trap_assertion_failed_id",
                     "__blood_trap_bounds_check_id", "__blood_trap_integer_overflow_id"}
    rt = lowering.load_retarget(upstream)
    run = lowering.run

    # Release builds skip *_tests.blood. Stage the same Nor implementation
    # under a regular filename, without extracting or rewriting any code.
    src = out / "src"
    src.mkdir()
    copyfile(STORE / "package.blood", src / "package.blood")
    copyfile(STORE / "store.blood", src / "store.blood")
    copyfile(STORE / "store_tests.blood", src / "nor.blood")
    copyfile(PROBE / "main.blood", src / "main.blood")
    front = out / "ir"
    run("blood", "build", lowering.ENTRY, "--release", "--emit", "ir", "--target",
        "wasm32-unknown-unknown", "-o", front, cwd=src)
    lowering.lower(front, out, rt)
    run("llvm-mc", "-triple=riscv32-unknown-none-elf", "-mattr=" + lowering.FEATURES,
        "-filetype=obj", PROBE / "entry.s", "-o", "entry.o", cwd=out)
    trace = run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                "--fatal-warnings", "--trace", "-T", PROBE / "ram.ld",
                "entry.o", "app.o", "-o", "store.elf", cwd=out)
    check(trace.splitlines() == ["entry.o", "app.o"], f"unexpected link inputs: {trace}")
    check(not run("llvm-nm", "-u", "store.elf", cwd=out), "unresolved symbols")
    return out / "store.elf"


def slot(seq, data):
    header = struct.pack("<4I", 0x42435356, seq, len(data), zlib.crc32(data))
    return (header + data).ljust(SLOT, b"\xff")


def exercise(elf):
    sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    load, = (addr for name, addr in sym.items() if name.startswith("blood$abstore_abstore.load_"))
    cpu = machine(elf)
    images = []

    def snapshot(m, pc, size, user):
        # Blood 0.0.25 RV32: load's a0 points to Nor { left: u64, image: [u8; 32768] }.
        images.append(m.mem_read(m.reg_read(rv.UC_RISCV_REG_A0) + 8, 2 * SLOT))

    cpu.hook_add(uc.UC_HOOK_CODE, snapshot, begin=load, end=load)
    cpu.emu_start(elf["e_entry"], sym["done"], timeout=2_000_000, count=4_000_000)
    check(cpu.reg_read(rv.UC_RISCV_REG_PC) == sym["done"], "store probe did not return")
    rc = cpu.reg_read(rv.UC_RISCV_REG_A0)
    check(rc == 0, f"Blood store probe failed at step {rc}")

    old = slot(1, bytes(i % 256 for i in range(336)))
    new = slot(2, b"\xa5" * 336)
    torn = new[:3] + b"\xff" + new[4:]
    check(len(images) == 3, f"expected three loads, saw {len(images)}")
    check(images[0] == old + b"\xff" * SLOT, "wrong first record")
    check(images[1] == old + torn, "unexpected bytes after interrupted commit")
    check(images[2] == old + new, "wrong records after retry")
    print("RV32 RAM NOR: 336-byte save/load, interrupted commit, recovery and retry passed")
    print("Link inputs: entry.o, app.o; no unresolved symbols")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    args = parser.parse_args()
    (ROOT / ".local").mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT / ".local") as out:
        with build(args.blood_esp.resolve(), Path(out)).open("rb") as stream:
            exercise(ELFFile(stream))
