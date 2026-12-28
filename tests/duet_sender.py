"""Separate sender-side fault tests. Change one ABI argument on the isolated CPU."""
from pathlib import Path
import sys

from duet_confirmed import Confirmed
from duet_contract import A0, BASE, END, LOW, TOP, check, run, rv, uc
from duet_sized import word
from duet_wire import ATTEMPTS, SLOTS, packets

LEN = rv.UC_RISCV_REG_A3
SPAN = (rv.UC_RISCV_REG_A1, rv.UC_RISCV_REG_A2)


def corrupt(image, target, wrong, fill):
    frames = packets()
    check(wrong != len(frames[target]), "missing send fault")
    tx, = [v for k, v in image.sym.items() if ".Wire_b4212858" in k]
    check(tx == BASE+0x994, "not the inspected sender")
    m = image.cpu(fill)
    sent, writes = [], []

    def inject(m, pc, n, _):
        turn = word(m, TOP)
        check(turn == len(sent) <= target and word(m, ATTEMPTS) == turn, "unexpected attempt")
        frame = frames[turn]
        src = m.reg_read(A0)
        check(LOW <= src and src+1536 <= TOP and tuple(m.reg_read(r) for r in SPAN) == (1536, 0)
              and m.reg_read(LEN) == len(frame) and m.mem_read(src, len(frame)) == frame,
              "not the proper sender input")
        sent.append(turn)
        if turn == target:
            check(word(m, SLOTS[target%2]) == 0, "target occupied")
            m.reg_write(LEN, wrong)

    def store(m, kind, addr, n, v, _):
        if sent and sent[-1] == target:
            writes.append((addr, n, v))

    m.hook_add(uc.UC_HOOK_CODE, inject, None, tx, tx)
    m.hook_add(uc.UC_HOOK_MEM_WRITE, store, None, SLOTS[0], END-1)
    run(image, m, {5: 8, 6: 6}.get(target, 10))
    check(sent == list(range(target+1)) and not writes and word(m, TOP) == target
          and word(m, ATTEMPTS) == target+1, "unexpected continuation or slot write")


def exercise(image):
    cases = set()
    for t, frame in enumerate(packets()):
        n = len(frame)
        for fill in (0xa5, 0x5a):
            for wrong in (0, n-1, n+1, 1536, 1537, 0xffffffff):
                corrupt(image, t, wrong, fill)
                cases.add((t, wrong, fill))
    check(len(cases) == 84, "incomplete sender faults")
    print(len(cases), "sender length faults stopped before any further slot store")


if __name__ == "__main__":
    exercise(Confirmed(Path(sys.argv[1])))
