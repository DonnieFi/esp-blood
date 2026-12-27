"""Link and run a separate First Light startup proof. No board or bootloader."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

from firstlight_rv32 import GPIO, MUX, PCR, RAW, RMT, Image, check, rv, uc
from timed_rv32 import OK, PRESS, TIMER, Timed, verify

MIE = 1 << 3
BAD_SP = 0xDEAD0000


def link(build, out):
    hashes = json.loads((ROOT / "docs/firstlight/provenance.json").read_text())["sha256"]
    for name in ("app.o", "entry.o"):
        check(hashlib.sha256((build / name).read_bytes()).hexdigest() == hashes[name],
              f"{name} does not match timed provenance")
    # Keep the original stack, MMIO primitives and return path in a private copy.
    subprocess.run(["llvm-objcopy", "--redefine-sym", "_start=abi_entry",
                    build / "entry.o", out / "abi.o"], check=True)
    subprocess.run(["llvm-mc", "-triple=riscv32-unknown-none-elf", "-mattr=+m,+a,+c,+zicsr",
                    "-filetype=obj", Path(__file__).with_name("entry.s"),
                    "-o", out / "startup.o"], check=True)
    elf = out / "startup.elf"
    subprocess.run(["ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                    "--fatal-warnings", "-T", ROOT / "firmware/firstlight-abi/ram.ld",
                    out / "startup.o", out / "abi.o", build / "app.o", "-o", elf], check=True)
    return elf


def start(image):
    m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
    for addr, size, prot, data in image.loads:
        if data:  # No stack or peripherals available to the startup prefix.
            m.mem_map(addr, (size + 4095) & ~4095, prot)
            m.mem_write(addr, data)
    m.reg_write(rv.UC_RISCV_REG_SP, BAD_SP)
    m.reg_write(rv.UC_RISCV_REG_MSTATUS, MIE)
    m.reg_write(rv.UC_RISCV_REG_MIE, 0x888)
    m.reg_write(rv.UC_RISCV_REG_MTVEC, 0x1001)
    m.emu_start(image.entry, 0, count=1)
    check(not m.reg_read(rv.UC_RISCV_REG_MSTATUS) & MIE, "first instruction did not mask interrupts")
    entry = image.sym["abi_entry"]
    m.emu_start(m.reg_read(rv.UC_RISCV_REG_PC), entry, count=16)
    check(m.reg_read(rv.UC_RISCV_REG_PC) == entry, "startup did not reach original entry")
    check(m.reg_read(rv.UC_RISCV_REG_SP) == BAD_SP, "startup changed SP before vector setup")
    return m


def during_tx(m, image):
    trial = Timed(image, (OK, OK), PRESS)

    def boundary(m, pc, size, name):
        trial.boundary(m, pc, size, name)
        if trial.primitive == ("esp_mmio_read32", RAW) and len(trial.frames) == 2:
            m.emu_stop()  # Before the load, after the receiver decoded the colour frame.

    for addr, size, prot, data in image.loads:
        if not data:
            m.mem_map(addr, size, prot)
    for base in (RMT, GPIO, MUX, PCR, TIMER):
        m.mmio_map(base, 4096, trial.read, base, trial.write, base)
    for name in ("esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
        pc = image.sym[name]
        m.hook_add(uc.UC_HOOK_CODE, boundary, name, begin=pc, end=pc)
    m.emu_start(image.sym["abi_entry"], 0, count=1_000_000)
    check(trial.active and trial.polls == [len(OK), 0] and
          trial.primitive == ("esp_mmio_read32", RAW), "missed in-flight load")


def fault(m, image, cause, value):
    vector = m.reg_read(rv.UC_RISCV_REG_MTVEC)
    check(vector == image.sym["trap"] and vector % 256 == 0, "wrong direct vector")
    check(not m.reg_read(rv.UC_RISCV_REG_MSTATUS) & MIE and not m.reg_read(rv.UC_RISCV_REG_MIE),
          "interrupts not masked")
    # Unicorn does not dispatch C6 traps. Supply only trap state and vector to
    # the real handler; do not trust the interrupted program's stack.
    record = (cause, m.reg_read(rv.UC_RISCV_REG_PC), value)
    for csr, word in zip((rv.UC_RISCV_REG_MCAUSE, rv.UC_RISCV_REG_MEPC, rv.UC_RISCV_REG_MTVAL), record):
        m.reg_write(csr, word)
    m.reg_write(rv.UC_RISCV_REG_SP, BAD_SP)
    trace = []
    m.hook_add(uc.UC_HOOK_CODE, lambda m, pc, *_: trace.append(pc))
    m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE,
               lambda *args: check(False, "data access after fault"))
    m.emu_start(vector, 0, count=32)
    check(trace[3:] == [image.sym["fault_park"]] * 29, "fault did not park within three instructions")
    saved = (rv.UC_RISCV_REG_T0, rv.UC_RISCV_REG_T1, rv.UC_RISCV_REG_T2)
    check(tuple(m.reg_read(reg) for reg in saved) == record, "fault record lost or corrupted")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path, help="timed First Light build directory")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=ROOT / ".local", prefix="startup-") as tmp:
        elf = link(args.build, Path(tmp))
        image = Image(elf)
        fault(start(image), image, 2, 0xFFFFFFFF)
        m = start(image)
        during_tx(m, image)
        fault(m, image, 5, RAW)
        print("Offline startup:", image.sha, "two injected traps,", verify(elf)["summary"]["passed"],
              "timed scenarios passed; hardware not tested")
