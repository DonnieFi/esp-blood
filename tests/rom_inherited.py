"""Passive First Light on one core from C6 ROM reset. No hardware I/O."""
import argparse
from pathlib import Path

from direct_inherited import CLOSED, READABLE, RTC, SELECT, SHA, TG, changed, fields, reads
from firstlight_rv32 import check, rv, uc
import rom_load as loader
from rom_main import TRACES
from rom_reset import CAUSE, PC

# New fixtures only. Leave the two original loader references, all guards,
# and both original USB configurations intact.
FLAGGED = "usb-ready-reset-flag"
check(FLAGGED not in TRACES and all(SHA not in table for table in
      (loader.BUS, loader.ORDER, loader.EXPECT)), "duplicate ROM fixture")
TRACES[FLAGGED] = (733, 324, 0, "7d2abbb4295ab21c8adaf7a9f8dd13b50d74368ac365c77f3fe59ebb2dde1042")
loader.BUS[SHA] = "bdb1c6fe20399a8a7b94aece2ebceae2aac3a2151dd4482768af03899679803f"
loader.ORDER[SHA] = (3260, "a3be0df8af5540e734edc1ec0a7e076373a19ab432bddaa10f44eadeb671934d")
loader.EXPECT[SHA] = (60, reads()*2)

# Missing inputs only. Explicitly pin the gaps rather than synthesizing
# any new words an updated program happens to ask for.
GATES = tuple(group+252 for group in TG)
EXTRA = {RTC+32: 0, RTC+36: 0, RTC+44: 0, 0x600B0C28: 0, 0x600B0C30: 0,
         0x600B0C38: 0, 0x600B0C40: 0, 0x6009603C: 1, 0x60096044: 1 << 22,
         0x60096048: 1, 0x60096050: 1 << 22,
         TG[0]+112: 0, TG[0]+116: 0, TG[1]+112: 0, TG[1]+116: 0}


def slot(addr):
    index, = (i for i, (a, *_) in enumerate(fields()) if a == addr)
    return index


class Survey(loader.Boot):
    def __init__(self, rom, elf, fill, *, opened=0, flag=False, drift=None, cut=None):
        super().__init__(rom, elf, SHA, fill)
        check(0 <= opened <= 2 and sum((flag, drift is not None, cut is not None)) <= 1,
              "ambiguous fixture")
        self.extra = {**EXTRA, **{a: READABLE if i < opened else CLOSED
                                 for i, a in enumerate(GATES)}}
        self.drift, self.cut = drift, cut
        self.frozen = None
        for page in TG:
            self.m.mmio_map(page, 4096, self.read, page, self.write, page)

        if flag:
            # The same external input from the reset vector onward. A distinct
            # truthy USB fixture binds the different main trace in Main.selected.
            check(self.io[0] == ("r", CAUSE, 1) and self.words[CAUSE] == 1, "reset input")
            self.usb = FLAGGED
            self.io[0] = ("r", CAUSE, 0x21)
            self.words[CAUSE] = 0x21
            self.app.expected, self.app.code = changed(slot(CAUSE), 0x21)
        elif drift:
            addr, value = drift
            check(opened == 2, "second survey requires both gates")
            self.drift_at = len(fields()) + slot(addr)
            if addr == SELECT:
                # A different legal selector still allows a complete second survey.
                self.app.expected, self.app.code = reads()+reads(value >> 16), 52
            else:
                self.app.expected, self.app.code = changed(slot(addr), value, True)
        elif cut is not None:
            check(cut in GATES and slot(cut) <= slot(GATES[min(opened, 1)]), "unreachable stop")
            address = self.app.image.sym["esp_mmio_read32"]
            self.m.hook_add(uc.UC_HOOK_CODE, self.before_read, None, address, address)
        elif opened != 2:
            self.app.expected, self.app.code = changed(slot(GATES[opened]), CLOSED)

    def transfer(self, m, pc, size, arg):
        super().transfer(m, pc, size, arg)
        check({a for a, *_ in fields() if a not in self.words} == self.extra.keys(),
              "unreviewed model inputs")
        self.words.update(self.extra)
        self.frozen = self.words.copy()

    def read(self, m, offset, size, page):
        if self.arrived and self.drift and self.app.index == self.drift_at:
            addr, value = self.drift
            check(page+offset == addr and self.words[addr] != value, "missing or misplaced drift")
            return self.app.sample(addr, size, value)
        return super().read(m, offset, size, page)

    def before_read(self, m, pc, size, arg):
        if m.reg_read(rv.UC_RISCV_REG_A0) == self.cut:
            m.emu_stop()  # Observation cut, NOT a modeled reply or timeout.

    def observe(self):
        self.run(1_000_000)
        check(self.arrived and self.app.entered and self.stack.written and self.words == self.frozen
              and self.loaded == self.reread == 1296 and len(self.flash.reads) == 351,
              "handoff or state drift")
        if self.cut is None:
            self.app.complete()
            check(self.app.primitive is None, "unfinished report")
        else:
            check(self.app.result is None and self.app.index == slot(self.cut)
                  and self.app.primitive == ("esp_mmio_read32", self.cut)
                  and self.m.reg_read(PC) == self.app.image.sym["esp_mmio_read32"],
                  "did not cut at requested read")
        return self.app.result


def verify(rom, elf):
    for fill in (0xA5, 0x5A):
        def observe(**kw):
            return Survey(rom, elf, fill, **kw).observe()

        codes = [observe(flag=True)] + [observe(opened=i) for i in range(3)]
        check(codes == [43, 48, 50, 60], "unexpected classification")
        for i, addr in enumerate(GATES):
            check(observe(opened=i, cut=addr) is None, "reported without a reply")
        changes = [(CAUSE, 0x21), (RTC+4, 199999), (RTC+28, 0), (RTC+36, 1 << 30),
                   (SELECT, 1 << 16), (GATES[0], CLOSED), (TG[1]+116, 2)]
        for change in changes:
            check(observe(opened=2, drift=change) == 52, "missed second-pass change")
        print(f"fill {fill:#x}: parks {codes}, {len(changes)} drifts at 52, two pre-read cuts.")
    print("One ROM-to-application core per run. No app peripheral writes or time guarantee.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rom", type=Path)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    verify(args.rom, args.elf)
