"""From repo root: python3 -B runtime/queue/queue_rv32.py "$BE"."""
import argparse
import importlib.util
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import unicorn as uc
from elftools.elf.elffile import ELFFile
from unicorn import riscv_const as rv

SOURCE = Path(__file__).resolve().parent
RX, RUN, RELEASE = 0x10000, 0x20000, 0x30000
OK, EMPTY, FULL, NO_MEMORY, INVALID = range(5)

# Only the scripted callback's return value is supplied by the simulator.
ENTRY = """
.globl _start, done, mock_radio
_start:
    la sp, __stack_top
    call esp_app_main
done: j done
mock_radio: ret
.section .stack,"aw",@nobits
.space 16384
"""


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(root, upstream, out):
    b = load(root / "tooling/build-firstlight.py")
    b.ENTRY = "radioqueue.main"
    b.MMIO = {"mock_radio"}  # exact import allowlist for app.o
    front = out / "ir"
    b.run("blood", "build", b.ENTRY, "--release", "--emit", "ir", "--target",
          "wasm32-unknown-unknown", "-o", front, cwd=SOURCE)
    b.lower(front, out, b.load_retarget(upstream))
    subprocess.run(["llvm-mc", "-triple=riscv32-unknown-none-elf", "-mattr=" + b.FEATURES,
                    "-filetype=obj", "-o", "entry.o"], input=ENTRY, cwd=out, text=True, check=True)
    trace = b.run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                  "--fatal-warnings", "--trace", "-T", root / "firmware/firstlight-abi/ram.ld",
                  "entry.o", "app.o", "-o", "queue.elf", cwd=out)
    b.check(trace.splitlines() == ["entry.o", "app.o"], f"unexpected link inputs: {trace}")
    return out / "queue.elf"


def trial(rt, elf, steps):
    cpu = rt.machine(elf)
    sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    pending = iter(request for request, _ in steps)
    expected = [OK] + [reply for _, reply in steps]
    replies = []

    def radio(m, pc, size, data):
        replies.append(m.reg_read(rv.UC_RISCV_REG_A0))
        m.reg_write(rv.UC_RISCV_REG_A0, next(pending, 0))

    cpu.hook_add(uc.UC_HOOK_CODE, radio, begin=sym["mock_radio"], end=sym["mock_radio"])
    cpu.emu_start(elf["e_entry"], sym["done"], count=10000, timeout=1_000_000)
    rt.check(cpu.reg_read(rv.UC_RISCV_REG_PC) == sym["done"], "did not return")
    rt.check(cpu.reg_read(rv.UC_RISCV_REG_SP) == sym["__stack_top"], "unbalanced stack")
    rt.check(cpu.reg_read(rv.UC_RISCV_REG_A0) == 0, "nonzero application exit")
    rt.check(replies == expected, f"wrong replies: {replies}, expected {expected}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    root = args.root.resolve()
    rt = load(root / "tests/runtime_rv32.py")
    with TemporaryDirectory(dir=SOURCE) as out:
        with build(root, args.blood_esp.resolve(), Path(out)).open("rb") as stream:
            elf = ELFFile(stream)
            trial(rt, elf, [
                (RUN, EMPTY), (RX | 255, OK), (RX, OK), (RX | 8, FULL),
                (RUN, 0x1ff), (RX | 8, OK), (RUN, 0x200), (RUN, 0x308), (RUN, EMPTY),
                (RX | 4, NO_MEMORY), (RELEASE | 0x200, OK), (RX | 4, OK), (RUN, 0x204),
            ])
            trial(rt, elf, [
                (RX | 9, OK), (RELEASE | 0x109, INVALID), (RUN, 0x109),
                (RELEASE | 0x109, OK), (RELEASE | 0x109, INVALID),
                (RX | 7, OK), (RUN, 0x107), (RELEASE | 0x109, INVALID),
                (RELEASE | 0x407, INVALID), (RELEASE | 0x107, OK), (RUN, EMPTY),
            ])
            print("RV32 simulation: queue order, pool exhaustion, ownership and reuse passed")
