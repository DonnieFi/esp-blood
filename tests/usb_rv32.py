"""Run the offline C6 diagnostic probe: python3 -B tests/usb_rv32.py "$BE"."""
import argparse
import importlib.util
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory

from elftools.elf.elffile import ELFFile
from firstlight_rv32 import Rejected, check
from runtime_rv32 import ROOT, machine
from unicorn import riscv_const as rv

EP1 = 0x6000F000
LINE = b"ALIVE\n"


def build(upstream, out):
    spec = importlib.util.spec_from_file_location("lowering", ROOT / "tooling/build-firstlight.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    b.ENTRY = "usbdiag.main"
    rt = b.load_retarget(upstream)
    check(b.run("blood", "--version").startswith("blood 0.0.25 "), "need Blood 0.0.25")
    front = out / "ir"
    b.run("blood", "build", b.ENTRY, "--release", "--emit", "ir", "--target",
          "wasm32-unknown-unknown", "-o", front, cwd=ROOT / "runtime/usb")
    entry, _ = b.lower(front, out, rt)  # only the two assembly MMIO imports
    b.run("llvm-mc", "-triple=riscv32-unknown-none-elf", "-mattr=" + b.FEATURES,
          "-filetype=obj", b.ABI / "entry.s", "-o", "entry.o", cwd=out)
    trace = b.run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                  "--fatal-warnings", "--trace", "-T", b.ABI / "ram.ld",
                  "entry.o", "app.o", "-o", "usb.elf", cwd=out)
    check(trace.splitlines() == ["entry.o", "app.o"], f"unexpected link inputs: {trace}")
    check(not b.run("llvm-nm", "-u", "usb.elf", cwd=out), "unresolved symbols")
    check(entry.lstrip("@") in b.run("llvm-nm", "usb.elf", cwd=out), "missing Blood entry")
    return out / "usb.elf"


def verify(trace, submitted, tail=b""):
    """Decode observed transactions. Every byte needs its own free indication."""
    packets = [bytearray()]
    ready = False
    for op, offset, size, value in trace:
        check(size == 4, "non-word access")
        if op == "read":
            check(offset == 4, "unexpected register read")
            check(not ready and len(packets[-1]) < len(LINE), "unexpected poll")
            ready = bool(value & 2)
        elif offset == 0:
            check(ready, "write without space")
            check(0 <= value <= 255, "non-byte data")
            packets[-1].append(value)
            ready = False
        else:
            check((offset, value) == (4, 1) and not ready, "invalid flush")
            packets.append(bytearray())
    check(not ready and packets == [LINE] * submitted + [tail], "wrong bytes or boundaries")


def exercise(elf):
    sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    check(elf.elfclass == 32 and elf["e_machine"] == "EM_RISCV"
          and elf["e_entry"] == sym["_start"], "not the RV32 probe")

    def trial(script, result, submitted, tail=b""):
        cpu = machine(elf)
        # The short literal shares the RX text page in the pinned SRAM layout.
        data = elf.get_section_by_name(".rodata")
        cpu.mem_write(data["sh_addr"], data.data())
        remaining = deque(script)
        trace = []

        def read(m, offset, size, user):
            check(remaining, "status script exhausted")
            status = remaining.popleft()
            trace.append(("read", offset, size, status))
            return status

        def write(m, offset, size, value, user):
            trace.append(("write", offset, size, value))

        cpu.mmio_map(EP1, 4096, read, None, write, None)
        cpu.emu_start(elf["e_entry"], sym["park"], timeout=1_000_000, count=2000)
        check(cpu.reg_read(rv.UC_RISCV_REG_PC) == sym["park"], "probe did not return")
        check(cpu.reg_read(rv.UC_RISCV_REG_A0) == result, "wrong pair of emit results")
        check(not remaining, "missing status reads")
        verify(trace, submitted, tail)
        return trace

    free = [2] * len(LINE)
    trial(free * 2, 0x00, 2)
    trial([0, 4], 0x11, 0)  # RX available does not grant TX space
    trial([4] + free, 0x10, 1)
    blocked = trial(free + [0], 0x01, 1)  # host does not drain after flush
    trial([2, 2, 0, 4], 0x22, 0, b"AL")
    for split in range(1, len(LINE)):
        trial(free[:split] + [4] + [6] * (len(LINE) - split), 0x20, 1)

    # Corrupt a real trace, requiring the intended failure, not any exception.
    for index, event, reason in (
        (0, ("read", 0, 4, 2), "unexpected register read"),
        (0, ("read", 4, 4, 4), "write without space"),
        (1, ("write", 0, 1, 65), "non-word access"),
        (1, ("write", 0, 4, 66), "wrong bytes or boundaries"),
        (-2, ("write", 4, 4, 3), "invalid flush"),
        (-2, ("read", 4, 4, 0), "unexpected poll"),
    ):
        changed = blocked.copy()
        changed[index] = event
        try:
            verify(changed, 1)
        except Rejected as exc:
            check(str(exc) == reason, f"unexpected rejection: {exc}")
        else:
            raise Rejected(f"accepted malformed trace: {reason}")
    print("RV32 USB: normal, busy, stalled, every split recovery and negative controls passed")
    print("Link inputs: entry.o, app.o; no unresolved symbols")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    args = parser.parse_args()
    (ROOT / ".local").mkdir(exist_ok=True)
    with (
        TemporaryDirectory(dir=ROOT / ".local") as out,
        build(args.blood_esp.resolve(), Path(out)).open("rb") as stream,
    ):
        exercise(ELFFile(stream))
