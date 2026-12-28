"""Compare the fixed-turn byte-count guard with the original two-stack program."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from struct import pack
import sys

from elftools.elf.elffile import ELFFile
from duet_contract import BASE, PC, ROOT, TOP, Image, check, duet_ledger, relink, run, uc
from duet_wire import SLOTS, exercise, packets

SHA = "6de97b90524363bfa9a9fb635f8e3e2781858f67200af5af46e3ec8e33b987c2"


class Sized(Image):
    def __init__(self, out):
        doc = ROOT / "docs/firstlight/duet-sized.json"
        check((out / "provenance.json").read_bytes() == doc.read_bytes(), "wrong extent manifest")
        proof = json.loads(doc.read_text())
        for base, field in ((ROOT, "inputs"), (out, "sha256")):
            for name, digest in proof[field].items():
                check(sha256((base / name).read_bytes()).hexdigest() == digest, "drift: " + name)
        check(duet_ledger.inspect(out) == proof["ledger"], "ledger mismatch")
        raw = (out / "duet.elf").read_bytes()
        check(sha256(raw).hexdigest() == SHA, "unknown extent candidate")
        elf = ELFFile(BytesIO(raw))
        self.text, self.ro, zero = (s.data() for s in elf.iter_segments(type="PT_LOAD"))
        check(len(self.text) == 25108 and len(self.ro) == 14 and not zero, "span sizes")
        self.sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
        self.poll, = (v for k, v in self.sym.items() if ".NetStack.poll_" in k)
        check(self.sym["_start"] == BASE and self.sym["park"] == BASE+64
              and self.sym["__stack_top"] == TOP, "entry and stack")


def word(m, addr):
    return int.from_bytes(m.mem_read(addr, 4), "little")


class Cut:
    """Disturb only the selected committed slot, just before the receiving turn."""
    def __init__(self, turn):
        check(1 <= turn <= 7, "not a receiving turn")
        self.turn, self.slot = turn, SLOTS[1-turn%2]
        self.packet = packets()[turn-1]
        self.turns, self.reads = [], []

    def attach(self, m):
        m.hook_add(uc.UC_HOOK_MEM_WRITE, self.begin, None, TOP, TOP+3)
        m.hook_add(uc.UC_HOOK_MEM_READ, self.read, None, self.slot+12, self.slot+12+1535)

    def begin(self, m, kind, a, n, t, _):
        if m.reg_read(PC) == BASE+46:
            return
        check(a == TOP and n == 4 and t == len(self.turns), "turn write")
        self.turns.append(t)
        if t == self.turn:
            check(word(m, self.slot) == t and word(m, self.slot+4) == len(self.packet)
                  and m.mem_read(self.slot+12, len(self.packet)) == self.packet, "not a real publication")
            self.change(m)

    def read(self, m, kind, a, n, v, _):
        if self.turns and self.turns[-1] == self.turn:
            check(n == 1 and a == self.slot+12+len(self.reads), "unexpected load")
            self.reads.append(m.mem_read(a, 1)[0])


class Length(Cut):
    def __init__(self, turn, length):
        super().__init__(turn)
        check(length != len(self.packet), "unchanged length")
        self.length = length

    def change(self, m):
        m.mem_write(self.slot+4, pack("<I", self.length))


def refuse(image, turn, length, fill):
    cut = Length(turn, length)
    m = image.cpu(fill)
    cut.attach(m)
    run(image, m, 7 if turn % 2 else 2)
    check(cut.turns == list(range(turn+1)) and not cut.reads and word(m, cut.slot) == turn
          and word(m, cut.slot+4) == length and word(m, TOP+4) == turn, "late refusal")


def controls(control, candidate):
    check(control.ro == candidate.ro and control.text[:60] == candidate.text[:60]
          and control.text != candidate.text, "startup, constants or identity")
    old, new = set(), set()
    for fill in (0x5a, 0xa5):
        for turn, packet in enumerate(packets(), 1):
            n = len(packet)
            if turn <= 4:
                # No payload write: the extra zero already exists after startup.
                cut = Length(turn, n+1)
                m = control.cpu(fill)
                cut.attach(m)
                run(control, m)
                check(cut.turns == list(range(8)) and bytes(cut.reads) == packet+b"\0",
                      "control did not consume the extra byte")
                old.add((fill, turn))
            for length in (0, 1, n-1, n+1, 1536, 1537, 0xffffffff):
                refuse(candidate, turn, length, fill)
                new.add((fill, turn, length))
    check(len(old) == 8 and len(new) == 98, "incomplete comparison")
    print(len(old), "extra-byte control reads;", len(new), "refusals before any frame byte")


if __name__ == "__main__":
    control, candidate = Image(Path(sys.argv[1])), Sized(Path(sys.argv[2]))
    relink(Path(sys.argv[2]))
    exercise(candidate)
    controls(control, candidate)
