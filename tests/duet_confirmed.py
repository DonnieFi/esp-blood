"""Final Duet candidate, independently pinned and compared to its sized control."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys

from elftools.elf.elffile import ELFFile
from duet_contract import BASE, ROOT, TOP, Image, check, duet_ledger, relink, run, uc
from duet_sized import Sized, refuse
from duet_wire import SLOTS, exercise, packets

SHA = "7b08744233949eeda4e8098653706bf4c3b96a8a68ddbc0812b42433165f2aa8"


class Confirmed(Image):
    def __init__(self, out):
        pin = ROOT / "docs/firstlight/duet-confirmed.json"
        check((out / "provenance.json").read_bytes() == pin.read_bytes(), "wrong tally manifest")
        doc = json.loads(pin.read_text())
        for base, field in ((ROOT, "inputs"), (out, "sha256")):
            for name, digest in doc[field].items():
                check(sha256((base / name).read_bytes()).hexdigest() == digest, "drift: " + name)
        check(duet_ledger.inspect(out) == doc["ledger"], "accounting drift")
        raw = (out / "duet.elf").read_bytes()
        check(sha256(raw).hexdigest() == SHA, "unknown tally variant")
        elf = ELFFile(BytesIO(raw))
        self.text, self.ro, zero = (s.data() for s in elf.iter_segments(type="PT_LOAD"))
        check(len(self.text) == 25108 and len(self.ro) == 14 and not zero, "unexpected segments")
        self.sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
        self.poll, = (v for k, v in self.sym.items() if ".NetStack.poll_" in k)
        check(self.sym["_start"] == BASE and self.sym["park"] == BASE+64
              and self.sym["__stack_top"] == TOP, "entry and stack")


def retained(image, m, cut, code):
    t = cut.turn
    start = SLOTS[t % 2]+12
    read = bytearray()

    def observe(m, kind, a, n, v, _):
        if cut.turns and cut.turns[-1] == t+1:
            check(n == 1 and a == start+len(read), "unexpected retained byte")
            read.extend(m.mem_read(a, 1))

    m.hook_add(uc.UC_HOOK_MEM_READ, observe, None, start, start+1535)
    run(image, m, code)
    check(read == (packets()[t-2] if t in (2, 3) else b""), "retained frame mismatch")


def compare(sized, final):
    from duet_faults import Fault, trial

    check(sized.text != final.text and sized.text[:60] == final.text[:60] and sized.ro == final.ro,
          "control mismatch")
    delayed = {1: (2, 2), 2: (4, 4), 3: (4, 4), 4: (5, 7)}
    old, new = set(), set()
    for fill in (0xa5, 0x5a):
        for t in range(1, 8):
            if t in delayed:
                last, code = delayed[t]
                m = sized.cpu(fill)
                cut = Fault(t, "held", t+1)
                cut.attach(m)
                retained(sized, m, cut, code)
                check(cut.turns == list(range(last+1)), "unexpected delayed refusal")
                old.add((t, fill))
            trial(final, t, "held", t+1, fill)
            new.add((t, fill))
            refuse(final, t, 343, fill)
    check(len(old) == 8 and len(new) == 14, "ticket collision coverage")
    print("8 delayed control stops; 14 same-turn candidate stops; 14 length regressions")


if __name__ == "__main__":
    previous, current = (Path(p) for p in sys.argv[1:])
    final = Confirmed(current)
    relink(current)
    exercise(final)
    compare(Sized(previous), final)
