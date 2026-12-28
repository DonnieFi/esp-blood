"""Exercise compiled LED refusals only. No attached device or running timer."""
from pathlib import Path
from struct import pack
import sys

from direct_arrival import Stack
from direct_owned import ELF, LOCK
from firstlight_rv32 import Image, check, uc
from rom_load import EXPECT, RTC
from rom_reset import CAUSE
from supervised_cpu import Trace


def verify(elf, other, noise, seed, status):
    image = Image(elf)
    check(image.sha == ELF and other in range(64) and other != 1, "wrong input")
    prefix = EXPECT[ELF][1]
    check(len(prefix) == 24 and prefix[19] == ("r", CAUSE, 1)
          and prefix[22:] == [("r", LOCK, 0), ("r", RTC, 0x13214)], "reference layout")
    stack = pack("<I", seed) * 4096
    clear = ("r", CAUSE, (noise & ~63) | 1)
    early = prefix[:19] + [("r", CAUSE, (noise & ~63) | other)]
    allowed = prefix[:19] + [clear] + prefix[20:22]
    # Even with an otherwise eligible reset, do not assume a lock is
    # closed, or that the flashboot / active watcher can be taken over.
    scenarios = [early, allowed + [("r", LOCK, status | 1)]]
    for bit in (12, 31):
        word = (status & ~0x80001000) | (1 << bit)
        scenarios.append(allowed + [("r", LOCK, 0), ("r", RTC, word)])

    for ops in scenarios:
        check(all(op == "r" for op, _, _ in ops), "write in refusal oracle")
        trace = Trace(image, ops)
        low = image.stack_top-len(stack)
        trace.m.mem_write(low, stack)
        probe = Stack(trace.m, image.stack_top)
        trace.run(34)
        check(not trace.m.query(uc.UC_QUERY_TIMEOUT) and probe.top-probe.low == 104
              and trace.m.mem_read(low, len(stack)-104) == stack[:-104],
              "unexpected timeout or stack range")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), *map(int, sys.argv[2:]))
