"""C6 TX transcript and a second decoder for the actual RV32 memory writes."""
import argparse
from pathlib import Path

from firstlight_rv32 import Image, check
from supervised_clock import MASK52, SNAP, VALID, fast, qualification
from supervised_cpu import Trace, early
from supervised_pins import (A, ENABLE, M8, M9, OFF, P, PCR_RESET, R, RESET, SOURCE, SYS,
                             SYS_RESET, TX, claim, controller, fields, routes, snapshot)

POWER, MODE, CONFIG = 0x700040, 0x8500001B, 0x20440
ROUTED, LED = 0x247, 256
RAW, STATE, RAM = R + 0x38, R + 0x28, R + 0x400
UPDATE, START, HALT = 1 << 24, 1, 128
DARK, LIT = (0, 0), (0x0C0401, 0x01040C)
ACK = [("w", R + 0x44, 1)]
RESETS = [("w", TX, CONFIG | bit) for bit in (2, 0, 4, 0)]
FAULT = [("w", SNAP, VALID), ("r", SNAP, VALID)]


def frame(rgb):
    """Generate a transcript from pixel values rather than firmware opcodes."""
    octets = bytes(component for c in rgb for component in (c >> 8 & 255, c >> 16, c & 255))
    symbols = []
    for byte in octets:
        for bit in range(7, -1, -1):
            high, low = (7, 6) if byte & (1 << bit) else (3, 9)
            symbols.append(high | 1 << 15 | low << 16)
    return symbols + [1400 | 1400 << 16] + [0] * 47


def decode(source, conf, words):
    check(len(words) == 96 and not any(words[49:]), "unterminated or dirty RAM")
    check((source >> 20) & 7 == 7 and (source & 0xFFFFF) == 64, "not XTAL / 1")
    divisor = (conf >> 8) & 255
    check(divisor == 4 and (conf >> 16) & 7 == 2, "not two blocks at XTAL / 4")
    tick_ns = divisor * 1_000_000_000 // 40_000_000
    bits, ns = 0, 0
    for word in words[:48]:
        check(word & 0x80008000 == 0x8000, "polarity")
        pair = ((word & 0x7FFF) * tick_ns, (word >> 16) * tick_ns)
        check(pair in ((300, 900), (700, 600)), "data pulse")
        bits = (bits << 1) | int(pair == (700, 600))
        ns += sum(pair)
    latch = words[48]
    low, high = latch & 0xFFFF, latch >> 16
    check(0 < low < 0x8000 and 0 < high < 0x8000 and (low + high) * tick_ns == 280000, "reset")
    g, r, b, gg, rr, bb = bits.to_bytes(6, "big")
    return (r << 16 | g << 8 | b, rr << 16 | gg << 8 | bb), ns + 280000


class Recorder:
    """Decode independent of the scripted read replies and expected LED colours."""
    def __init__(self):
        self.frames = []
        self.source = None
        self.filled = {}
        self.enabled = False

    def output(self, addr, word):
        if addr == SOURCE:
            self.source = word
        if addr == P + 0x24:
            self.enabled = True
        if addr == P + 0x28:
            self.enabled = False
        if RAM <= addr < RAM + 384:
            i = (addr - RAM) // 4
            check(i not in self.filled, "duplicate symbol")
            self.filled[i] = word
        if addr == TX and word & 1:
            check(self.enabled, "TX without output")
            self.frames.append(decode(self.source, word, [self.filled[i] for i in range(96)]))
            self.filled.clear()


class Wire(Trace):
    def __init__(self, image, ops):
        super().__init__(image, ops)
        self.rec = Recorder()

    def access(self, kind, addr, size, data=None):
        if kind == "w":
            self.rec.output(addr, data)
        return super().access(kind, addr, size, data)


def sample(t):
    return fast(t & MASK52)


def set_reg(reg, word):
    return [("w", reg, word), ("r", reg, word)]


def wired(enable=LED, route=ROUTED):
    return (snapshot(fields(enable), controller(POWER, MODE, CONFIG))
            + [("r", M8, 0x1800), ("r", M9, 0x1B00)]
            + routes(route, OFF) + [("r", ENABLE, enable)])


def setup():
    return ([("r", SOURCE, PCR_RESET)] + set_reg(SOURCE, PCR_RESET & ~(1 << 22))
            + set_reg(SOURCE, POWER & ~(1 << 22)) + set_reg(SOURCE, POWER)
            + [("r", SOURCE - 4, 1), ("r", SYS, SYS_RESET)] + set_reg(SYS, MODE)
            + set_reg(TX, CONFIG) + [("w", R + 0x70, 1), ("w", TX, CONFIG | UPDATE)]
            + [("r", TX, CONFIG)] + set_reg(M8, 0x1800) + set_reg(M9, 0x1B00) + wired(0, OFF)
            + set_reg(A, ROUTED) + wired(0) + [("w", P + 0x24, LED), ("r", ENABLE, LED)] + wired())


def down(stop=False):
    ops = [("r", 0x600B019C, 0xFFFFFFFF), ("r", 0x600960E8, 1), ("r", P + 0x62C, 1),
           ("w", P + 0x28, LED), ("r", ENABLE, 0)]
    if stop:
        ops += [("r", 0x600B019C, 0xFFFFFFFF), ("r", 0x600B0198, 0xFFFFFFFF),
                ("r", SOURCE - 4, 1), ("r", SOURCE, POWER), ("r", SYS, MODE),
                ("r", TX, CONFIG), ("w", TX, CONFIG | HALT), ("w", TX, CONFIG | HALT | UPDATE)]
    return ops


def load(rgb):
    return (RESETS + [(op, RAM + 4 * i, value) for op in ("w", "r")
                      for i, value in enumerate(frame(rgb))] + [("r", STATE, 0)])


def prepared(t, rgb):
    return (wired() + load(rgb) + sample(t) + sample(t + 4480)
            + wired() + [("w", TX, CONFIG | UPDATE), ("r", TX, CONFIG)] + sample(t + 4510)
            + [("r", RAW, 0), ("r", STATE, 0), ("r", TX, CONFIG),
               ("w", TX, CONFIG | START), ("r", TX, CONFIG)])


def poll(t, raw=0, status=0x202):
    return [("r", RAW, raw), ("r", STATE, status)] + sample(t)


def transfer(t, rgb, duration=None):
    minimum = 5415 if rgb == LIT else 5402
    observed = t + 4550 + (minimum if duration is None else duration)
    return (prepared(t, rgb) + sample(t + 4550) + poll(observed)
            + poll(observed + 32, 1, 49) + ACK + wired())


def boot(t=0, a=RESET, b=RESET):
    return qualification(t=t & MASK52) + claim(a, b) + setup()


def three(t=0):
    return (transfer(t + 33000, DARK) + transfer(t + 48000, LIT)
            + transfer(t + 63000, DARK))


def verify(elf):
    image = Image(elf)
    early(image)
    counts = {}

    def expect(ops, status):
        trial = Wire(image, ops)
        trial.run(status)
        counts[status] = counts.get(status, 0) + 1
        return trial.rec

    for t, a, b in ((0, RESET, RESET), (-40000, OFF, RESET), (-52000, RESET, OFF),
                    ((1 << 32) - 68800, OFF, OFF)):
        actual = expect(boot(t, a, b) + three(t) + down(), 0)
        check(not actual.enabled and actual.frames == [(DARK, 337600), (LIT, 338400),
                                                       (DARK, 337600)], "decoded wire mismatch")

    # A lost persistent change must be observed before the next transition.
    prefix = qualification() + claim()
    config = setup()
    changes = {SOURCE, SYS, TX, M8, M9, A, P + 0x24}
    for i, (op, addr, value) in enumerate(config):
        if op != "w" or addr not in changes or (addr == TX and value != CONFIG):
            continue
        target = ENABLE if addr == P + 0x24 else addr
        read = config[i + 1]
        check(read == ("r", target, value), "missing immediate readback")
        # TX bit zero is a write trigger; for ENABLE it is an unrelated pin.
        # Corrupt the divider or the actual GPIO8 latch instead.
        mask = 256 if target in (TX, ENABLE) else 1
        expect(prefix + config[:i + 1] + [("r", target, value ^ mask)]
               + (down() if target == ENABLE else []), 21)
    committed = config.index(("w", TX, CONFIG | UPDATE)) + 1
    for bit in controller()[6][2]:
        expect(prefix + config[:committed] + [("r", TX, CONFIG ^ (1 << bit))], 21)
    # No strobe sampled from a write-trigger field is replayed.
    dirty = {TX: 0x01800007, R + 0x58: 1 << 20, R + 0x1C: 0xC006, R + 0x24: 0xC006}
    def noisy(seq):
        return [(op, addr, v | (dirty.get(addr, 0) if op == "r" else 0)) for op, addr, v in seq]
    expect(noisy(boot() + three() + down()), 0)
    for i in (0, 2, 8):
        _, addr, value = config[i]
        expect(prefix + config[:i] + [("r", addr, value ^ (1 << 31))], 21)
    # Drift during the last route validation occurs after enabling GPIO8.
    expect(prefix + config[:-1] + [("r", ENABLE, 0x300)] + down(), 21)
    start = boot()
    before = start + wired()
    symbols = load(DARK)
    for index in range(96):
        i = len(RESETS) + 96 + index
        _, addr, val = symbols[i]
        expect(before + symbols[:i] + [("r", addr, val ^ 1 << (index % 32))] + down(), 22)
    for bit in (0, 8, 9, 21, 22, 23):
        expect(before + symbols[:-1] + [("r", STATE, 1 << bit)] + down(), 22)
    armed = before + symbols
    t = 33000
    for bad in (FAULT, sample(t) + FAULT, sample(t) + sample(t - 1),
                sample(t) + sample(t + 16001), sample(t) * 257,
                [item for i in range(257) for item in sample(t + i)]):
        expect(armed + bad + down(), 23)
    low = armed + sample(t) + sample(t + 4480)
    expect(low + wired()[:-1] + [("r", ENABLE, 0)] + down(), 22)
    update = low + wired() + [("w", TX, CONFIG | UPDATE)]
    expect(update + [("r", TX, CONFIG ^ 256)] + down(), 22)
    expect(update + [("r", TX, CONFIG)] + FAULT + down(), 23)
    issued = start + prepared(t, DARK)
    expect(issued[:-5] + [("r", RAW, 1)] + down(), 22)
    expect(issued[:-4] + [("r", STATE, 0x200)] + down(), 22)
    expect(issued[:-3] + [("r", TX, CONFIG ^ 256)] + down(), 22)
    expect(issued[:-1] + [("r", TX, CONFIG ^ 256)] + down(True), 24)
    for bit in controller()[6][2]:
        expect(update + [("r", TX, CONFIG ^ (1 << bit))] + down(), 22)
        expect(issued[:-1] + [("r", TX, CONFIG ^ (1 << bit))] + down(True), 24)
    expect(issued + FAULT + down(True), 26)
    sent = t + 4550
    watching = issued + sample(sent)
    expect(watching + [("r", RAW, 0), ("r", STATE, 0x200)] + FAULT + down(True), 26)
    expect(watching + poll(sent + 5500, 0, 0) + poll(sent + 5700, 1, 49) + down(True), 24)
    expect(watching + poll(sent + 5700, 1, 49) + down(True), 24)
    expect(watching + poll(sent + 5401) + poll(sent + 5850, 1, 49) + down(True), 24)
    late = watching + poll(sent + 5402)
    for bit in range(1, 14):
        expect(late + poll(sent + 5600, 1 | 1 << bit, 49) + down(True), 24)
    for bit in (9, 10, 11, 21, 22, 23):
        expect(late + poll(sent + 5600, 1, 49 | 1 << bit) + down(True), 24)
    cap = t + 4510 + 16000
    expect(late + poll(cap + 1, 1, 49) + down(True), 24)
    expect(late + poll(cap) + down(True), 24)
    at_cap = late + poll(cap, 1, 49) + ACK + wired()
    expect(at_cap + wired() + load(LIT) + sample(48000) + down(), 23)
    expect(at_cap + transfer(cap + 1000, LIT) + transfer(cap + 16000, DARK) + down(), 0)
    expect(watching + [op for i in range(256) for op in poll(sent + i + 1)] + down(True), 24)
    expect(watching + poll(sent) * 256 + down(True), 26)
    end = late + poll(sent + 5600, 1, 49) + ACK
    clear = wired().index(("r", RAW, 0))
    expect(end + wired()[:clear] + [("r", RAW, 1)] + down(True), 24)
    # A lit frame has eight extra 100 ns ticks and cannot borrow the dark deadline.
    lit = start + transfer(t, DARK) + prepared(48000, LIT) + sample(52550)
    error = lit + poll(52550 + 5414) + poll(52550 + 5480, 1, 49)
    rec = expect(error + down(True), 24)
    check(len(rec.frames) == 2 and rec.frames[-1][0] == LIT, "retried a failed frame")
    # A missing gate prohibits even STOP. A failed disable must not report success.
    for i, bad in ((0, 0), (1, 2), (2, 0), (4, LED)):
        op, addr, _ = down()[i]
        expect(start + three() + down()[:i] + [(op, addr, bad)], 25)
    for i in range(5, 11):
        op, addr, _ = down(True)[i]
        expect(error + down(True)[:i] + [(op, addr, 0)], 24)
    expect(noisy(error + down(True)), 24)
    print("XTAL TX by park code:", counts, "simulated pulses only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
