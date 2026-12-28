"""Single CPU, pinned post-init C6 loader and the supervised First Light probe."""
import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack

from app_frame import built, controls, elf_controls
from firstlight_rv32 import END, SRAM, check, rv, uc
from loader_reference import verify as loader_check
from sdk_handoff import Factory, JUMP, MD5_RESULT, RESET_CALL, SELECTED, TABLE_OK, VERIFIED
from startup import verify as startup
from supervised_clock import qualification
from supervised_session import BOX, DARK, LIT, STEP, STEPS, Session
from supervised_tx import RAW, Recorder, Wire, down
from supervised_watch import FEED

PROBE = "c8dd6363eb19e873a8385e0bd71d7030bb755870ca556ea12859c5eabba95816"
APP = "9d9798ccc4207e9f4042d104d068611bc2c6cfd273344ea9f4271d5ad66085e7"
DIRTY = [("r", BOX + i, 0xA5A5A5A5) for i in range(0, 16, 4)]
MAP_WRITES = {0x6000237C, 0x60002380}
TIMED = MAP_WRITES | {0x600B0C10}
SELECTED_WRITES = TIMED | {0x60002384, 0x6000E000, 0x6000E004, 0x6000E018,
                           0x6000E01C, 0x60096084, 0x600AF804, 0x600AF81C, 0x600C8004}
STACK = SRAM + 0xC000
SP = rv.UC_RISCV_REG_SP
HISTORY = [MD5_RESULT, TABLE_OK, SELECTED, VERIFIED, JUMP, SRAM]


class Trial(Wire):
    def __init__(self, image, expected):
        # Do not construct a second CPU or load an application ELF here.
        self.image, self.expected = image, expected
        self.index = 0
        self.primitive = self.result = None
        self.entered = False
        self.rec = Recorder()


class Joined(Factory):
    def __init__(self, sdk, raw, image, ops, evidence=None, interrupt=False):
        super().__init__(sdk, raw, Trial(image, ops))
        self.interrupt = interrupt
        self.cut = self.vector_refused = False
        self.bottom = BOX
        self.mail = []
        self.sdk_writes = set()
        self.app_writes = []
        self.end_rx = SRAM + len(next(data for _, _, _, data in image.loads if data))
        # Input only. Loaded before SDK execution and outside the first 64 KiB.
        # Ordinary loader cases leave all sixteen bytes untouched.
        m = self.m
        check(m.mem_read(BOX, 16) == b"\xa5" * 16, "unexpected mailbox")
        if evidence is not None:
            check([a for _, a, _ in evidence] == list(range(BOX, BOX + 16, 4)), "bad grant shape")
            m.mem_write(BOX, pack("<4I", *(v for _, _, v in evidence)))
        for page in (0x20001000, 0x60010000, 0x60008000, 0x60009000):
            m.mmio_map(page, 4096, self.read, page, self.write, page)
        m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.ram, None, SRAM, END - 1)
        m.hook_add(uc.UC_HOOK_BLOCK, self.block)
        stop = image.sym["park"] + 2
        m.hook_add(uc.UC_HOOK_CODE, self.refusal, None, stop, stop)

    def boundary(self, m, pc, size, name):
        check(self.started, "app before jump")
        self.trial.boundary(m, pc, size, name)
        if (self.interrupt and self.trial.primitive == ("esp_mmio_read32", RAW)
                and len(self.trial.rec.frames) == 2):
            self.cut = True
            m.emu_stop()  # Before the poll. Inject the exception separately.

    def block(self, m, pc, size, _):
        if self.started:
            check(SRAM <= pc and pc + size <= self.end_rx, "execution escaped app")

    def ram(self, m, access, addr, size, value, _):
        if BOX <= addr < BOX + 16:
            check(self.started and access == uc.UC_MEM_READ and size == 4, "mailbox interference")
            expected = self.trial.access("r", addr, size)
            check(m.mem_read(addr, 4) == pack("<I", expected), "unmodeled ticket")
            self.mail.append(addr)
        elif self.started:
            sp = m.reg_read(SP)
            check(self.trial.entered and STACK <= sp <= addr < addr + size <= BOX
                  and not sp % 16, f"out-of-stack RAM access {addr:#x}, SP {sp:#x}")
            self.bottom = min(self.bottom, addr)

    def refusal(self, m, pc, size, _):
        check(self.started and not self.trial.entered and m.reg_read(SP) > BOX, "bad early refusal")
        self.vector_refused = True
        m.emu_stop()

    def write(self, m, offset, size, value, base):
        if self.started:
            self.app_writes.append((base + offset, value))
        else:
            self.sdk_writes.add(base + offset)
        super().write(m, offset, size, value, base)

    def expect(self, code, frames, feeds):
        self.start()
        check(self.history == HISTORY and self.started and self.trial.result == code, "handoff/park")
        check(self.sdk_writes == SELECTED_WRITES and self.ticks == 8, "SDK MMIO set or LP profile")
        check(self.trial.index == len(self.trial.expected) and not self.trial.primitive, "bus tail")
        check(self.mail == list(range(BOX, BOX + 16, 4)), "unexpected evidence reads")
        check([pair for pair, _ in self.trial.rec.frames] == frames, "wrong sequence")
        check(sum(addr == FEED for addr, _ in self.app_writes) == feeds, "service mismatch")
        check(not self.trial.rec.enabled and self.bottom < BOX and self.m.reg_read(SP) == BOX,
              "unknown exit or stack")
        return BOX - self.bottom


def verify(sdk, elf):
    loader_check(sdk, elf)
    image, raw, text = built(elf, PROBE)
    check(sha256(raw).hexdigest() == APP, "image identity changed")
    print("ELF controls:", elf_controls(elf), "frame controls:", controls(raw, image.sha, text))
    s = Session().play()
    good = Joined(sdk, raw, image, s.finish(), s.input)
    observed = good.expect(0, [DARK, LIT, DARK], s.feeds)
    print("Joined post-init SDK run:", len(text), "RX,", len(raw), "framed,",
          len(good.app_writes), "app MMIO writes,", s.feeds, "service, deepest observed stack access", observed)
    absent = Joined(sdk, raw, image, qualification(lp=1024) + DIRTY)
    absent.expect(15, [], 0)
    check(not any(a in (0x60091024, 0x60091574, 0x60091578) for a, _ in absent.app_writes),
          "pin activity without grant")
    print("Absent synthetic grant: refused before pin takeover")

    # Negative controls independently exercise the SDK's own error paths.
    bad_table = Joined(sdk, raw, image, [])
    bad_table.table[112] ^= 1
    bad_table.start()
    check(bad_table.history == [MD5_RESULT, RESET_CALL] and not bad_table.started
          and not bad_table.events and bad_table.sdk_writes == MAP_WRITES, "table rejection")
    for i, expected in ((0, []), (296, [("xor", False)]), (-33, [("xor", False)]),
                        (-1, [("xor", True), ("digest", False)])):
        damaged = bytearray(raw)
        damaged[i] ^= 1
        trial = Joined(sdk, bytes(damaged), image, [])
        trial.start()
        check(trial.history == [MD5_RESULT, TABLE_OK, SELECTED, RESET_CALL]
              and not trial.started and trial.sdk_writes == (TIMED if expected else MAP_WRITES)
              and trial.events == expected,
              f"wrong rejection at {i}")

    # The vector check must precede stack use on the direct SDK path.
    vector = Joined(sdk, raw, image, [])
    site = image.sym["abi_entry"]
    def coerce(m, pc, size, _):
        check(m.reg_read(rv.UC_RISCV_REG_MTVEC) == image.sym["trap"], "missing original vector")
        m.reg_write(rv.UC_RISCV_REG_MTVEC, image.sym["trap"] | 1)

    vector.m.hook_add(uc.UC_HOOK_CODE, coerce, None, site, site)
    vector.start()
    check(vector.history == HISTORY and vector.vector_refused and not vector.app_writes
          and vector.bottom == BOX and not vector.mail, "coerced vector accepted")
    # With an artificial grant, neither missing clocks nor a bad RMT
    # acknowledgment can reach another service request.
    clock = qualification(lp=1024)[:10]
    check(clock[-1][1] == 0x60010000 + 0x13C, "unexpected CPU prefix")
    missing = Joined(sdk, raw, image, clock + [("r", 0x600B019C, 0)], s.input)
    missing.start()
    check(missing.history == HISTORY and missing.trial.result == 10 and not missing.app_writes
          and not missing.mail and missing.trial.index == len(clock) + 1, "missing gate")

    head = Session().play(STEPS[:9], {})
    t = 96000 + 9 * STEP
    broken = (head.ops + head.read(t, True) + head.bracket(t + 1024)
              + head.frame(t + 3000, LIT, True) + down(True))
    failed = Joined(sdk, raw, image, broken, head.input)
    failed.expect(24, [DARK, LIT], head.feeds)

    # Separate from the natural SDK-to-app jump: Unicorn does not dispatch
    # C6 exceptions. Stop after the second START and supply explicit trap
    # state to the installed vector with an invalid stack.
    stopped = Joined(sdk, raw, image, s.finish(), s.input, interrupt=True)
    stopped.start()
    check(stopped.history == HISTORY and stopped.cut and stopped.trial.rec.enabled
          and len(stopped.trial.rec.frames) == 2, "did not interrupt active frame")
    snapshot = (len(stopped.app_writes), stopped.trial.index)
    startup.fault(stopped.m, image, 5, RAW)
    check(snapshot == (len(stopped.app_writes), stopped.trial.index), "further app bus activity")
    print("Five loader rejections, vector/clock/TX refusals, one externally injected trap; "
          "no reset execution, board or optical evidence")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk", type=Path)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    verify(args.sdk, args.elf)
