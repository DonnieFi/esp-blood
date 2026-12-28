"""Unmodified ROM and SDK instructions through the compiled no-grant application."""
import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack

from firstlight_rv32 import END, SRAM, check, rv, uc
from rom_init import Init
from rom_load import SAMPLES
from rom_main import PC, RA, SP, SP0, TG1
from rom_sdk import LAYOUT, TOP
from rom_window import SIZE, Window
from sdk_handoff import JUMP, MD5_RESULT, RESET_CALL, SELECTED
from sdk_init import BSS, BSS_SIZE, SLOW
from sdk_load import A0
from sdk_session import APP, BOX, HISTORY, PROBE, STACK, built
from supervised_clock import (
    CTRL,
    HIGH,
    LOW,
    PRE,
    SNAP,
    TIMER,
    UPDATE,
    VALID,
    qualification,
    setup,
    slow,
)
from supervised_cpu import Trace
from timer_boot import APB

# Expected park code, peripheral reads, peripheral writes, grant reads.
RESULT = {"absent": (15, 174, 14, 4), "gated": (10, 11, 0, 0), "pending": (11, 120, 4, 0)}


class Probe(Trace):
    def __init__(self, m, image, words, fill, case):
        self.m, self.image, self.words = m, image, words
        self.primitive = self.result = None
        self.entered = False
        self.index = self.reads = self.writes = self.mail = 0
        self.stack = set()
        self.low = BOX
        self.case = case
        self.visits = 0
        if case == "gated":
            self.expected = PRE + [("r", APB, 0)]
        elif case == "pending":
            self.expected = (setup() + slow(1024)
                             + [("w", SNAP, VALID), ("r", SNAP, 0), ("w", SNAP, UPDATE)]
                             + [("r", SNAP, UPDATE)] * 64)
        else:
            dirty = int.from_bytes(bytes([fill]) * 4, "little")
            self.expected = qualification(lp=1024) + [("r", BOX+i, dirty) for i in range(0, 16, 4)]
        self.expected = [(k, a, 0 if a == SLOW else v) for k, a, v in self.expected]
        for key in ("esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
            pc = image.sym[key]
            m.hook_add(uc.UC_HOOK_CODE, self.boundary, key, pc, pc)

    def boundary(self, m, pc, size, key):
        if key == "park":
            check(self.entered and self.primitive is None and self.index == len(self.expected)
                  and m.reg_read(SP) == BOX and m.reg_read(A0) == RESULT[self.case][0]
                  and size == 2 and m.mem_read(pc, size) == b"\x01\xa0", "unexpected terminal state")
            self.visits += 1
            if self.visits <= 64:
                return  # actually execute the self-jump, without a host PC change
        super().boundary(m, pc, size, key)

    def sample(self, addr, size):
        word = self.access("r", addr, size)
        self.reads += 1
        if addr not in (CTRL+4, CTRL+8, LOW, HIGH, SNAP):
            check(self.words[addr] == word, f"inherited state {addr:#x}")
            return self.words[addr]
        # Only the changing counter/status samples are scripted.
        return word

    def output(self, addr, size, word):
        check(addr in (CTRL, SNAP, TIMER), "unexpected app output")
        self.access("w", addr, size, word)
        self.writes += 1
        if addr == TIMER:
            self.words[addr] = word

    def memory(self, m, kind, addr, size):
        if BOX <= addr < BOX+16:
            check(kind == uc.UC_MEM_READ and addr == BOX + self.mail*4 and size == 4,
                  "mailbox interference")
            word = self.access("r", addr, size)
            check(m.mem_read(addr, size) == pack("<I", word), "mailbox changed")
            self.mail += 1
            return
        sp = m.reg_read(SP)
        check(self.entered and STACK <= sp <= addr < addr+size <= BOX and not sp % 16,
              "out-of-stack data")
        self.low = min(addr, self.low)
        span = range(addr, addr+size)
        if kind == uc.UC_MEM_WRITE:
            self.stack.update(span)
        else:
            check(self.stack.issuperset(span), "dirty app stack read")

    def complete(self):
        check(self.visits == 65 and (self.result, self.reads, self.writes, self.mail) == RESULT[self.case]
              and self.index == len(self.expected) and self.m.reg_read(PC) == self.image.sym["park"],
              "expected refusal not reached")


class Factory(Init):
    def __init__(self, rom, root, elf, fill, case):
        super().__init__(rom, root, fill)
        m = self.m
        self.image, raw, _ = built(elf, PROBE)
        check(sha256(raw).hexdigest() == APP and len(raw) == 65648, "different factory frame")
        self.code = self.image.loads[0][3]
        self.end = self.image.code[0][1]
        check(len(self.code) == 10000 and self.end == SRAM+9998 and self.image.stack_top == BOX,
              "different app layout")
        self.window = Window(root, raw, self.words, self.devices.pages)
        self.history = []
        self.started = self.jumping = False
        self.copies = self.ram = 0
        self.low_factory = TOP
        for addr, word in SAMPLES.items():
            self.words.setdefault(addr, 0 if case == "gated" and addr == APB else word)
        self.probe = Probe(m, self.image, self.words, fill, case)
        m.mmio_map(TIMER, 4096, self.read, TIMER, self.write, TIMER)
        for pc in HISTORY[:-1] + [RESET_CALL]:
            m.hook_add(uc.UC_HOOK_CODE, self.checkpoint, None, pc, pc)

    def after_init(self, m):
        check(m.mem_read(SRAM, SIZE+16) == bytes([self.fill]) * (SIZE+16), "app preset")
        self.window.start(m, self.flash.deny)

    def checkpoint(self, m, pc, size, arg):
        self.history.append(pc)
        check(self.done and self.history == HISTORY[:len(self.history)], "unexpected SDK path")
        if pc == MD5_RESULT:
            check(m.reg_read(A0) == 0, "partition comparison")
        elif pc == SELECTED:
            pos = m.reg_read(A0) + 8
            check(m.reg_read(A0+1) == 0xFFFFFFFF
                  and m.mem_read(pos, 8) == pack("<II", 0x10000, 1536000), "factory position")
        elif pc == JUMP:
            check(size == 2 and m.reg_read(rv.UC_RISCV_REG_S3) == SRAM
                  and self.low_factory == 0x4087E040 and self.ram == 116668, "jump target or trace")
            self.window.seal()
            check(self.copies == 5000 and m.mem_read(SRAM, SIZE+16) ==
                  self.code.ljust(SIZE+16, bytes([self.fill])), "app, gap, stack or mail mismatch")
            # Emulator permissions only: the SDK executes the transfer itself.
            m.mem_protect(SRAM, (len(self.code)+4095) & ~4095, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
            self.jumping = True

    def rom_block(self, *args):
        check(not self.started, "app returned to ROM")
        super().rom_block(*args)

    def rom_read(self, *args):
        check(not self.started, "app read ROM")
        super().rom_read(*args)

    def stage(self, m, pc, size, arg):
        if not self.jumping:
            return super().stage(m, pc, size, arg)
        check(SRAM <= pc < pc+size <= self.end, "outside app RX")
        if not self.started:
            self.history.append(pc)
            check(self.history == HISTORY and m.reg_read(RA) == JUMP+2 and m.reg_read(SP) == 0x4087E200
                  and m.reg_read(rv.UC_RISCV_REG_GP) == 0 and m.reg_read(rv.UC_RISCV_REG_MSTATUS) == 8
                  and m.reg_read(rv.UC_RISCV_REG_MIE) == 0 and m.reg_read(rv.UC_RISCV_REG_MTVEC) == 0x40001501,
                  "wrong SDK handoff state")
            self.started = True

    def read(self, m, offset, size, page):
        if self.started:
            return self.probe.sample(page+offset, size)
        if self.done:
            return self.window.read(m, page+offset, size)
        return super().read(m, offset, size, page)

    def write(self, m, offset, size, value, page):
        if self.started:
            return self.probe.output(page+offset, size, value)
        if self.done:
            return self.window.write(m, page+offset, size, value)
        return super().write(m, offset, size, value, page)

    def memory(self, m, kind, addr, size, value, arg):
        if not self.done:
            return super().memory(m, kind, addr, size, value, arg)
        if self.started:
            return self.probe.memory(m, kind, addr, size)
        store = kind == uc.UC_MEM_WRITE
        pc = m.reg_read(PC)
        self.ram += 1
        if SRAM <= addr < addr+size <= SRAM+len(self.code):
            if store:
                offset = addr - SRAM
                check(size == 4 and offset == (self.copies * 4) % len(self.code)
                      and pc == (0x40870996 if self.copies < 2500 else 0x40870CF2),
                      "unrecognized copy pass")
                if self.copies >= 2500:
                    check(pack("<I", value) == self.code[offset:offset+4], "wrong final app word")
                self.copies += 1
        elif 0x4087C610 <= addr < addr+size <= TOP:
            self.low_factory = min(self.low_factory, addr)
        elif any(a <= addr < addr+size <= a+n for a, _, n, _ in LAYOUT):
            check(not store or (addr == 0x40875784 and size == 4), "unexpected segment write")
        else:
            check(BSS <= addr < addr+size <= BSS+BSS_SIZE or (not store and SP0 <= addr < addr+size <= END),
                  "unexpected factory RAM access")
        if store:
            self.written.update(range(addr, addr+size))
        else:
            check(self.written.issuperset(range(addr, addr+size)), "dirty factory read")
            value = int.from_bytes(m.mem_read(addr, size), "little")
        self.window.record(b"w" if store else b"r", addr, size, value, pc)


def verify(rom, root, elf):
    for case, fill in (("absent", 0xA5), ("absent", 0x5A), ("gated", 0xA5), ("pending", 0xA5)):
        boot = Factory(rom, root, elf, fill, case)
        boot.run()
        check(boot.started and boot.words[TG1] == 0x4C000 and
              boot.m.mem_read(BOX, 16) == bytes([fill]) * 16, "unexpected grant or watchdog state")
        app = boot.probe
        app.complete()
        print(f"{case}/{fill:#x}: {app.reads} reads, {app.writes} timer writes, {app.mail} grant reads,"
              f" {BOX-app.low} B observed stack, park {app.result} for {app.visits-1} jumps")
    print("Simulated only. No time grant, pin acquisition or frames. Hardware NO-GO.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rom", "sdk", "elf"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    verify(args.rom, args.sdk, args.elf)
