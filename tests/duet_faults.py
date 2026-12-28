"""One wrong descriptor, byte or counter in an otherwise self-contained exchange."""
import gc
import json
from pathlib import Path
from struct import pack
import sys

from duet_confirmed import Confirmed, SHA
from duet_contract import END, TOP, check, relink, run, uc
from duet_sized import Cut, Sized, word
from duet_wire import ATTEMPTS, SLOTS, checksum, packets


class Fault(Cut):
    def __init__(self, turn, field, seed):
        super().__init__(turn)
        self.field, self.seed = field, seed
        self.expect = self.packet
        self.tag = turn
        self.writes = []

    def attach(self, m):
        super().attach(m)
        m.hook_add(uc.UC_HOOK_MEM_WRITE, self.record, None, SLOTS[0], END-1)

    def record(self, m, kind, addr, n, value, _):
        if self.turns and self.turns[-1] >= self.turn:
            self.writes.append((addr, n, value))

    def change(self, m):
        s, t, k, x = self.slot, self.turn, self.field, self.seed
        check(word(m, ATTEMPTS) == t and word(m, s+8) == checksum(self.packet)
              and word(m, SLOTS[t%2]) == 0, "fault precondition")
        if k == "ticket":
            self.tag = x if x != t else t ^ 1
            m.mem_write(s, pack("<I", self.tag))
            self.expect = b""
        elif k == "length":
            m.mem_write(s+4, pack("<I", x if x != len(self.packet) else x+1))
            self.expect = b""
        elif k == "checksum":
            m.mem_write(s+8, pack("<I", checksum(self.packet) ^ (1 << (x%32))))
        elif k in ("bit", "arp"):
            i = (x//8) % len(self.packet)
            data = bytearray(self.packet)
            data[i] ^= 1 << (x%8)
            self.expect = bytes(data)
            m.mem_write(s+12+i, bytes([data[i]]))
            if k == "arp":
                # A wrong producer value, carrying its own consistent lab checksum.
                # The receiver must check the actual announcement fields.
                check(t == 5, "not an ARP turn")
                m.mem_write(s+8, pack("<I", checksum(data)))
        elif k == "held":
            m.mem_write(SLOTS[t%2], pack("<I", x or 1))
            self.tag = 0
        elif k == "attempts":
            m.mem_write(ATTEMPTS, pack("<I", 8+x%0xfffffff8))
            self.tag = 0
        else:
            raise AssertionError("unknown fault")

    def finish(self, m):
        t = self.turn
        check(self.turns == list(range(t+1)) and bytes(self.reads) == self.expect, "wrong read prefix")
        check(word(m, self.slot) == self.tag and word(m, TOP) == t, "wrong ticket or turn")
        allowed = [(self.slot, 4, 0)] if self.field in ("held", "attempts") else []
        check(self.writes == allowed, "unexpected slot store during refusal")
        other = word(m, SLOTS[t%2])
        check(other == ((self.seed or 1) if self.field == "held" else 0), "unexpected publication")
        if self.field == "attempts":
            count = 8 if t < 7 else 8+self.seed%0xfffffff8
        elif self.field == "held":
            count = min(7, t+1)
        else:
            count = t
        check(word(m, ATTEMPTS) == count, "unexpected send attempt")


def trial(image, turn, field, seed, fill):
    check(0 <= seed <= 0xffffffff and 0 <= fill <= 255, "bad generated values")
    case = Fault(turn, field, seed)
    m = image.cpu(fill)
    case.attach(m)
    # The fault is applied during execution. Determine the expected return
    # independently of whether the selected turn was reached.
    code = {"held": 10, "attempts": 12}.get(field, 7 if turn % 2 else 2)
    if field in ("held", "attempts") and turn in (5, 6):
        code = 8 if turn == 5 else 6
    run(image, m, code)
    case.finish(m)


def exercise(image):
    fixed = 0
    for turn in range(1, 8):
        for field in ("ticket", "length", "checksum", "bit", "held", "attempts"):
            for seed, fill in ((0, 0xa5), (0xffffffff, 0x5a)):
                trial(image, turn, field, seed, fill)
                fixed += 1
    for i in range(42):
        trial(image, 5, "arp", 8*i+i%8, 0x5a)
    check(fixed == 84, "missing cases")
    print(fixed, "bad slot or send trials plus 42 incorrect ARP bytes with consistent sums refused")


def sweep(image):
    count = 0
    for turn, frame in enumerate(packets(), 1):
        for i in range(len(frame)):
            trial(image, turn, "bit", 8*i+i%8, (turn+i)%256)
            count += 1
            if count % 64 == 0:
                gc.collect()
        print("turn", turn, "cumulative byte positions", count, flush=True)
    check(count == 1502, "incomplete byte coverage")


def stream(image):
    names = ("ticket", "length", "checksum", "bit", "held", "attempts")
    for line in sys.stdin:
        args = json.loads(line)
        try:
            turn, field, seed, fill = args
            trial(image, turn, names[field], seed, fill)
            error = None
        except Exception as exc:
            error = repr(exc)
        print(json.dumps([args, error]), flush=True)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    elf = json.loads((out / "provenance.json").read_text())["sha256"]["duet.elf"]
    candidate = Confirmed(out) if elf == SHA else Sized(out)
    relink(out)
    if sys.argv[2:] == ["--stream"]:
        stream(candidate)
    elif sys.argv[2:] == ["--sweep"]:
        sweep(candidate)
    else:
        check(not sys.argv[2:], "unknown mode")
        exercise(candidate)
