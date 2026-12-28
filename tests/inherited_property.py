"""A valid selector can change the final report; a masked hazard must short-circuit."""
from pathlib import Path
import sys

from direct_arrival import Stack
from direct_inherited import SELECT, SHA, fields, reads
from firstlight_rv32 import Image, check, uc
from supervised_cpu import Trace


def verify(elf, first, second, noise, position, pass_no):
    image = Image(elf)
    check(image.sha == SHA, "unreviewed passive ELF")
    hazards = [(i, mask, code) for i, (_, _, mask, code) in enumerate(fields()) if mask]
    check(len(hazards) == 47 and 0 <= position < len(hazards) and pass_no in (0, 1),
          "unexpected hazard grid")
    sweep = reads(first) + reads(second)
    for i, (op, addr, bits) in enumerate(sweep):
        if addr == SELECT:
            word = noise if i < len(fields()) else ~noise
            sweep[i] = (op, addr, bits | (word & 0xfffcffff))

    def run(ops, code):
        trace = Trace(image, ops)
        Stack(trace.m, image.stack_top)
        trace.run(code)
        check(not trace.m.query(uc.UC_QUERY_TIMEOUT) and trace.primitive is None, "incomplete")

    run(sweep, 60+first if first == second else 52)
    index, mask, code = hazards[position]
    choices = [1 << bit for bit in range(32) if mask & (1 << bit)]
    index += pass_no*len(fields())
    op, addr, word = sweep[index]
    run(sweep[:index] + [(op, addr, word ^ choices[noise % len(choices)])], 52 if pass_no else code)


if __name__ == "__main__":
    verify(Path(sys.argv[1]), *map(int, sys.argv[2:]))
