"""Drive one noise-equivalent report and one exact refusal prefix on RV32."""
from pathlib import Path
import sys

from beacon_rv32 import CAUSE, CONF, ENA, GATE, RAW, SHA, STATE, line
from firstlight_rv32 import Image, check, uc
from supervised_cpu import Trace


def verify(elf, flag, noise, cursor, field, bit):
    image = Image(elf)
    check(image.sha == SHA, "unreviewed beacon")
    check(0 <= cursor <= 6 and flag in (0, 1), "bad inputs")
    target, mask = [(GATE, 1 << (bit % 2)), (ENA, 1 << bit),
                    (STATE, 1 << (bit % 16)), (CONF, 2)][field]
    allowed = {CAUSE: 0xffffffc0, GATE: 0xfffffffc, RAW: 0xfffffff7,
               STATE: 0xffff0000, CONF: 4}
    ops = []
    stop = None
    committed = 0
    for kind, addr, word in line(1 | (flag << 5)):
        if kind == "r":
            word |= noise & allowed.get(addr, 0)
            if addr == target and committed == cursor:
                check(stop is None, "duplicate fault")
                stop = ops + [("r", addr, word ^ mask)]
        else:
            committed += 1
        ops.append((kind, addr, word))
    check(stop is not None, "no fault")
    for transcript, result in ((ops, 74 + flag), (stop, 73 if cursor else 72)):
        trace = Trace(image, transcript)
        trace.run(result)
        check(not trace.m.query(uc.UC_QUERY_TIMEOUT), "CPU timeout")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), *map(int, sys.argv[2:]))
