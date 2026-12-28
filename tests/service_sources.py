"""Compare the two scripted services with their original RV32 controls."""
import argparse
import json
import re
import sys
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import health_rv32 as health
import runtime_rv32 as rt
from elftools.elf.elffile import ELFFile
from unicorn import riscv_const as rv

sys.path[:0] = [str(rt.ROOT / "tooling"), str(rt.ROOT / "runtime/queue")]
import queue_rv32 as queue
import service_roots as ports
from elf_ledger import digest, require
from queue_rv32 import EMPTY, FULL, INVALID, NO_MEMORY, OK, RELEASE, RUN, RX

CONTROL = {"queue": "53a09934f7f461eb410e85875ec477667770cf9676f7d60513eec3b4d5be2112",
           "health": "63780e1abdbce32d9ccda77981d23604d2ea2474246abb369925d53ceb33a0a7"}


def exercise(elf, name):
    # Without any scripted register hook the exchange must preserve A0.
    symbols = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    callback = symbols[ports.PROFILES[name][1]]
    for word in (0, 0x12345678, 0xffffffff):
        cpu = rt.machine(elf)
        cpu.reg_write(rv.UC_RISCV_REG_A0, word)
        cpu.reg_write(rv.UC_RISCV_REG_RA, symbols["done"])
        cpu.emu_start(callback, symbols["done"], count=4, timeout=1_000_000)
        require(cpu.reg_read(rv.UC_RISCV_REG_PC) == symbols["done"] and
                cpu.reg_read(rv.UC_RISCV_REG_A0) == word, "unhooked exchange is not an identity")
    if name == "health":
        # Its link-inventory message describes the reference only.
        with redirect_stdout(StringIO()):
            health.exercise(elf)
        return
    # Same two ordered command sequences as the queue script's CLI.
    queue.trial(rt, elf, [
        (RUN, EMPTY), (RX | 255, OK), (RX, OK), (RX | 8, FULL),
        (RUN, 0x1ff), (RX | 8, OK), (RUN, 0x200), (RUN, 0x308), (RUN, EMPTY),
        (RX | 4, NO_MEMORY), (RELEASE | 0x200, OK), (RX | 4, OK), (RUN, 0x204),
    ])
    queue.trial(rt, elf, [
        (RX | 9, OK), (RELEASE | 0x109, INVALID), (RUN, 0x109),
        (RELEASE | 0x109, OK), (RELEASE | 0x109, INVALID),
        (RX | 7, OK), (RUN, 0x107), (RELEASE | 0x109, INVALID),
        (RELEASE | 0x407, INVALID), (RELEASE | 0x107, OK), (RUN, EMPTY),
    ])


def verify(be, tag):
    require(re.fullmatch(r"[a-z0-9]+", tag), "choose a lowercase alphanumeric tag")
    paths = [rt.ROOT / ".local" / ("service-"+tag+k) for k in ("ref", "a", "b")]
    require(all(not p.exists() and not p.is_symlink() for p in paths), "choose a fresh output tag")
    old, first, second = paths
    expected = json.loads(ports.PIN.read_bytes())
    for name, pin in CONTROL.items():
        path = old / name
        path.mkdir(parents=True)
        control = queue.build(rt.ROOT, be, path) if name == "queue" else health.build(be, path)
        require(digest(control.read_bytes()) == pin, "unexpected original "+name)
        with control.open("rb") as stream:
            exercise(ELFFile(stream), name)
    for suffix in "ab":
        require(ports.build(be, tag+suffix) == expected, "different service receipt")
    files = list(map(Path, expected["shared"]))
    for name, info in expected["profiles"].items():
        files.extend(Path(name, f) for f in info["sha256"])
        for build in (first, second):
            with (build / name / (name+".elf")).open("rb") as stream:
                exercise(ELFFile(stream), name)
    for path in files:
        require((first / path).read_bytes() == (second / path).read_bytes(), "different artifact: "+str(path))
    print("Matched", len(files), "artifacts. Unhooked returns, queue and progress cases passed on all six ELFs.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("tag")
    args = parser.parse_args()
    verify(args.blood_esp.resolve(), args.tag)
