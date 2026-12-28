"""Original C6 ROM -> pinned SDK -> RTC witness. Only synthetic flash and clocks."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from struct import pack

from app_frame import built, controls, elf_controls
from firstlight_rv32 import SRAM, check, rv, uc
from rom_factory import Factory
from rom_flash import ACCESS, CONFIG
from rom_init import Init
from rom_load import SAMPLES
from rom_main import PC, RTC, SP, TG0, TG1
from rom_sdk import TOP
from rom_watch import DELAY, FEED, HOLD, LOCK
from rom_window import SIZE, Window
from rtc_witness import CTRL, LIMIT, REQUIRED, SHA, TIMER, UPDATE, pair, path, profile
from sdk_handoff import JUMP, RESET_CALL
from sdk_session import BOX, HISTORY, STACK
from supervised_cpu import Trace

FRAME = "59dcb2690e44c43505a072fc2a56dbeb4dbf4c2a9e41954b3fd76ceea13a6a1e"
EDGE = LIMIT - 10
TRACES = {
    0: "ebc1514c9740f9399b57a2f59dad28c1d831d15662995c81f05e635bd10ab0ac",
    EDGE: "9a79b13551811ba6f1416fd4e948e69dea65dd17a8823cb1a8dc4a44dbba9af6",
    EDGE+1: "6cd72187e2d806b8ff1561f226fe85a40504e1e0f9b9b925561a424e36a88459",
}


class ClockWindow(Window):
    """Same read-only flash model. Rotate the actual SDK samples on UPDATE."""

    def __init__(self, root, raw, words, pages, bias):
        super().__init__(root, raw, words, pages)
        self.bias = self.ticks = bias
        self.samples = []
        self.timer = []

    def record(self, op, addr, size, word, pc):
        super().record(op, addr, size, word, pc)
        if CTRL <= addr < CTRL + 16:
            self.timer.append((pc, op, addr, word))
            if addr == CTRL + 4:
                self.samples.append(word)

    def seal(self):
        check(self.active and self.pending is None and self.pages == {0: 1, 255: 1, 1: 2}
              and not self.words[ACCESS] and self.words[CONFIG] == 4, "final mappings")
        check(all(self.cover) and not self.digest.events and self.digest.result == self.app[-32:],
              "partial image")
        check(b"Loaded app from partition at offset 0x10000" in self.serial, "missing factory log")
        expected = []
        for tick in range(self.bias+1, self.bias+9):
            expected += [(0x4086EF1E, b"r", CTRL, 0), (0x4086EF22, b"w", CTRL, UPDATE[2]),
                         (0x4086EF24, b"r", CTRL+4, tick), (0x4086EF2A, b"r", CTRL+8, 0)]
        check(self.timer == expected and self.ticks == self.bias+8, "SDK timer trace")
        check((self.fetches, len(self.serial), self.registers, self.events) == (32901, 715, 6715, 162900)
              and self.trace.hexdigest() == TRACES[self.bias], "witness factory trace")
        self.active = False


@dataclass(frozen=True)
class Sample:
    # Hypothetical ticks since a zero-origin arm. The CPU can read ONLY
    # the latched pair; the extra times never enter its address space.
    live: int
    lag: int = 0
    wait: int = 0


class Observer(Trace):
    """Keep the real entry, stack and post-SDK registers. No app RAM inputs."""

    def __init__(self, m, image, window, values, expected, code):
        self.m, self.image, self.window = m, image, window
        self.values = iter(values)
        self.bus = []
        self.live = self.wait = 0
        self.expected, self.code = expected, code
        self.entered = False
        self.index = self.writes = self.visits = 0
        self.primitive = self.result = None
        self.stack = set()
        for key in ("esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
            pc = image.sym[key]
            m.hook_add(uc.UC_HOOK_CODE, self.boundary, key, pc, pc)

    def boundary(self, m, pc, size, key):
        if key == "park":
            check(self.index == len(self.expected) and self.primitive is None and self.entered
                  and m.reg_read(SP) == BOX and m.reg_read(rv.UC_RISCV_REG_A0) == self.code
                  and size == 2 and m.mem_read(pc, size) == b"\x01\xa0", "terminal state")
            self.visits += 1
            if self.visits <= 64:
                return
        super().boundary(m, pc, size, key)

    def sample(self, addr, size):
        if self.wait:
            check(addr == CTRL, "expected first read after UPDATE")
            self.live += self.wait
            self.wait = 0
        word = self.access("r", addr, size)
        samples = self.window.samples
        if addr in (CTRL+4, CTRL+8, CTRL+12, CTRL+16):
            value = samples[-1 if addr <= CTRL+8 else -2]
            value = value >> 32 if addr in (CTRL+8, CTRL+16) else value & 0xFFFFFFFF
        else:
            value = self.window.words[addr]
        check(word == value, f"unexpected inherited register {addr:#x}")
        self.bus.append(("r", addr, value))
        return value

    def output(self, addr, size, word):
        check(("w", addr, word) == UPDATE, "non-snapshot write")
        self.access("w", addr, size, word)
        self.writes += 1
        self.bus.append(("w", addr, word))
        event = next(self.values)
        if event is not None:  # None models an ignored trigger.
            check(event.live >= self.live and 0 <= event.lag <= event.live and event.wait >= 0,
                  "inconsistent observation clock")
            self.live, self.wait = event.live, event.wait
            self.window.samples.append(event.live - event.lag)

    def memory(self, m, kind, addr, size):
        sp = m.reg_read(SP)
        check(self.entered and STACK <= sp <= addr < addr+size <= BOX and sp % 16 == 0,
              "non-stack app data or mailbox")
        span = range(addr, addr+size)
        if kind == uc.UC_MEM_WRITE:
            self.stack.update(span)
        else:
            check(self.stack.issuperset(span), "dirty stack read")


class Boot(Factory):
    """Keep Factory's entry, mapping, RAM and ROM contracts; pin this payload separately."""

    def __init__(self, rom, root, elf, fill, bias, values, expected, code, overflow=False):
        # Factory.__init__ pins a different, mailbox-based ELF. Start at
        # the same ROM reset model, without installing that app or its hooks.
        Init.__init__(self, rom, root, fill)
        self.initial_hold = self.words[HOLD]
        self.image, raw, text = built(elf, SHA)
        self.code = self.image.loads[0][3]
        self.end = self.image.code[0][1]
        check(len(raw) == 65648 and sha256(raw).hexdigest() == FRAME and self.image.stack_top == BOX
              and self.end == SRAM+1550 and self.code == text + b"\0\0", "witness frame")
        self.window = ClockWindow(root, raw, self.words, self.devices.pages, bias)
        self.history, self.arm = [], []
        self.started = self.jumping = False
        self.copies = self.ram = 0
        self.low_factory = TOP
        for addr, word in SAMPLES.items():
            self.words.setdefault(addr, word)
        for addr in (RTC+36, 0x600B0C28, 0x600B0C30, 0x600B0C38, 0x600B0C40):
            self.words.setdefault(addr, 1 << 30 if overflow and addr == 0x600B0C38 else 0)
        self.probe = Observer(self.m, self.image, self.window, values, expected, code)
        self.m.mmio_map(TIMER, 4096, self.read, TIMER, self.write, TIMER)
        for pc in HISTORY[:-1] + [RESET_CALL]:
            self.m.hook_add(uc.UC_HOOK_CODE, self.checkpoint, None, pc, pc)

    def write(self, m, offset, size, value, page):
        a = page + offset
        if not self.started:
            if a in (HOLD, FEED, CTRL) or (a == RTC and (value >> 31)) or (a == LOCK and self.arm):
                self.arm.append((m.reg_read(PC), a, value))
            if self.arm and a in (0x600B0400, 0x600B040C, 0x600B0C34, 0x600B0C44):
                raise RuntimeError("late timebase reconfiguration")
        super().write(m, offset, size, value, page)

    def memory(self, m, kind, addr, size, value, arg):
        if (self.done and not self.started and kind == uc.UC_MEM_WRITE
                and SRAM <= addr < SRAM + len(self.code)):
            pc = m.reg_read(PC)
            offset = addr - SRAM
            check(size == 4 and offset == self.copies*4 % len(self.code)
                  and pc == (0x40870996 if self.copies < 388 else 0x40870CF2), "app copy order")
            if self.copies >= 388:
                check(pack("<I", value) == self.code[offset:offset+4], "wrong final app word")
            self.copies += 1
            self.ram += 1
            self.written.update(range(addr, addr+size))
            self.window.record(b"w", addr, size, value, pc)
            return
        super().memory(m, kind, addr, size, value, arg)

    def checkpoint(self, m, pc, size, arg):
        if pc != JUMP:
            return super().checkpoint(m, pc, size, arg)
        self.history.append(pc)
        check(self.done and self.history == HISTORY[:-1] and size == 2
              and m.reg_read(rv.UC_RISCV_REG_S3) == SRAM, "SDK jump path")
        check(self.low_factory == 0x4087E040 and self.ram == 103781, "SDK memory trace")
        self.window.seal()
        check(self.arm == [(0x40020E0C, HOLD, 612000), (0x40020EFA, FEED, 1 << 31),
                           (0x40020F00, RTC, 0xC007EA00), (0x40020EE0, LOCK, 0)]
              + [(0x4086EF22, CTRL, UPDATE[2])] * 8, "watchdog/snapshot order")
        check(self.copies == 776 and m.mem_read(SRAM, SIZE+16) ==
              self.code.ljust(SIZE+16, bytes([self.fill])), "app, gap, stack or mailbox")
        m.mem_protect(SRAM, 4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        self.jumping = True

    def complete(self):
        p = self.probe
        check(self.started and self.history == HISTORY and p.visits == 65 and p.result == p.code
              and p.bus == p.expected
              and self.m.reg_read(PC) == self.image.sym["park"] and p.stack
              and p.writes == p.expected.count(UPDATE) and not list(p.values)
              and self.m.mem_read(BOX, 16) == bytes([self.fill])*16
              and self.words[TG0] == 0x48000 and self.words[TG1] == 0x4C000, "incomplete run")


def cases():
    p = profile(0)
    yield "ordinary", 0, [Sample(1024), Sample(1025)], path(), 96, False
    at = path(0, (LIMIT-3, LIMIT-2, LIMIT-1, LIMIT))
    yield "last", EDGE, [Sample(LIMIT-1), Sample(LIMIT)], at, 96, False
    yield "wait", EDGE, [Sample(LIMIT-1), Sample(LIMIT, wait=1)], at, 96, False
    lag = REQUIRED - 1
    yield "lag", EDGE, [Sample(LIMIT-1), Sample(LIMIT+lag, lag=lag)], at, 96, False
    for name in ("synced", "stale-hold"):
        yield name, 0, [Sample(389999), Sample(390000)], path(0, (7, 8, 389999, 390000)), 96, False
    late = path(0, (LIMIT-3, LIMIT-2, LIMIT-1, LIMIT+1))
    yield "late", EDGE, [Sample(LIMIT-1), Sample(LIMIT+1)], late[:-len(p)], 86, False
    yield "old", EDGE+1, [], p + pair(LIMIT-2, LIMIT-1), 86, False
    yield "lost", 0, [Sample(1024), None], path()[:-len(p)-10] + pair(8, 1024)[:3], 85, False
    idx = p.index(("r", 0x600B0C38, 0))
    yield "flag", 0, [], p[:idx] + [("r", 0x600B0C38, 1 << 30)], 84, True


def bounds(boot, name):
    """Counterfactuals, not emulated reset delivery or silicon measurements."""
    if name in ("old", "lost", "flag"):
        return
    # Give no credit for time before arm. Only use the observed hold/selector
    # and captures; the final two SDK snapshots cannot date the enable.
    shift = 1 + ((boot.words[DELAY] >> 16) & 3)
    period = boot.arm[0][2] << shift
    times = boot.window.samples
    check(len(times) == 10 and all(a < b for a, b in pairwise(times)), "snapshot history")
    minimum = period - times[-1]
    check((minimum >= REQUIRED) == (boot.probe.result == 96), "wrong RTC threshold")
    # Contrast an accepted hold request with only its visible readback.
    # Under the stale hypothesis the slow domain kept its initial hold.
    actual = (boot.initial_hold << shift) if name == "stale-hold" else period
    left = actual - boot.probe.live
    expected = {"last": 57344, "wait": 57343, "lag": 1, "late": 57343,
                "synced": 834000, "stale-hold": 10000, "ordinary": 1222975}
    check(left == expected[name] and not boot.probe.wait, "unexpected shadow budget")
    if name == "late":
        # A policy subtracting the last SDK sample would accept this late input.
        check(minimum == REQUIRED-1 and period - (times[-1]-times[7]) >= REQUIRED,
              "missing false origin counterexample")
    return left


def verify(rom, root, elf):
    image, raw, text = built(elf, SHA)
    check(elf_controls(elf) == 10 and controls(raw, image.sha, text) == 36, "image controls")
    want = {"ordinary": (134, 2, 96), "last": (134, 2, 96), "late": (100, 2, 86),
            "wait": (134, 2, 96), "lag": (134, 2, 96), "synced": (134, 2, 96),
            "stale-hold": (134, 2, 96),
            "old": (44, 0, 86), "lost": (93, 2, 85), "flag": (33, 0, 84)}
    for fill in (0xA5, 0x5A):
        remaining = want.copy()
        visible = {}
        for name, *inputs in cases():
            boot = Boot(rom, root, elf, fill, *inputs)
            boot.run()
            boot.complete()
            left = bounds(boot, name)
            visible[name] = (boot.window.trace.digest(), boot.probe.bus, boot.probe.result,
                             bytes(boot.m.mem_read(STACK, BOX-STACK)))
            check((boot.probe.index, boot.probe.writes, boot.probe.result) == remaining.pop(name),
                  "scenario counts or park code")
            print(f"{fill:#x} {name}: {boot.probe.index} accesses, {boot.probe.writes} UPDATE, "
                  f"park {boot.probe.result}, shadow ticks {left}")
        check(not remaining and visible["last"] == visible["wait"] == visible["lag"]
              and visible["synced"] == visible["stale-hold"], "missing or distinguishable pair")
    print("20 ROM boots; 3 pinned SDK traces. At-capture bound only. No time grant. Hardware NO-GO.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rom", "sdk", "elf"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    verify(args.rom, args.sdk, args.elf)
