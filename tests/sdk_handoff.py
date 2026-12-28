"""One SDK partition-to-First-Light run, starting after bootloader_init. No device."""
import argparse
from hashlib import md5
from pathlib import Path
from struct import pack

from app_frame import built
from firstlight_rv32 import GPIO, MUX, PCR, RMT, SRAM, Rejected, check, rv, uc
from loader_reference import pinned, verify as loader_check
from sdk_load import A0, CONFIG, PAGE, PART, RA, SP, XIP, Loader
from standalone import Park
from timer_boot import APB, OK, PRESS, RELEASE, RESET, TIMER, Clocked, sequence

TABLE_HASH = "5295e8c42d6fb5f95e4e8a185932c6191d27cfc5078322475347e40e71af815a"
POST_INIT, RESET_CALL, JUMP = 0x4086B934, 0x4087008A, 0x4086FC6A
TABLE_OK, SELECTED, VERIFIED = 0x4086B97A, 0x4086B998, 0x4086FABA
I2C_CLOCK, BUS = 0x600AF018, 0x600C8004
ANALOG = (0x6000E000, 0x6000E004, 0x6000E018, 0x6000E01C, 0x60096084,
          0x600AF81C, 0x600AF820, 0x600AF804)
MD5_RESULT = 0x40870E28


class Factory(Loader):
    def __init__(self, sdk, raw, trial):
        super().__init__(sdk, raw)
        self.trial = trial
        self.table = bytearray(pinned(sdk / "partition_table/partition-table.bin", TABLE_HASH))
        self.history = []
        self.md = self.table_hash = None
        self.started = False
        # CPU-side chip-size lookup via the synthetic ROM's flash descriptor.
        m = self.m
        check(m.mem_read(PART, 8) == b"\xa5" * 8, "unexpected preset partition")
        m.mem_write(0x4087FFEC, pack("<I", 0x4087F000))
        m.mem_write(0x4087F004, pack("<I", 4194304))
        self.pages[7] = 4  # stale, unrelated mapping must disappear
        self.hw = {**dict.fromkeys(ANALOG, 0), I2C_CLOCK: 4, BUS: 3}
        for base in (0x6000E000, 0x600AF000, 0x600C8000, 0x600B1000, PCR, GPIO, MUX, TIMER, RMT):
            m.mmio_map(base, 4096, self.read, base, self.write, base)
        for pc in (TABLE_OK, SELECTED, VERIFIED, JUMP, SRAM, RESET_CALL, MD5_RESULT):
            m.hook_add(uc.UC_HOOK_CODE, self.record, None, pc, pc)
        # Claim normally installs two extra pages at app entry. Both already
        # exist here, shared with the SDK. Keep the original boundary checks.
        for name in ("esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
            pc = trial.image.sym[name]
            m.hook_add(uc.UC_HOOK_CODE, self.boundary, name, pc, pc)

    def boundary(self, m, pc, size, name):
        check(self.started, "application reached before SDK handoff")
        Park.boundary(self.trial, m, pc, size, name)

    def record(self, m, pc, size, _):
        self.history.append(pc)
        if pc == MD5_RESULT:
            check(self.table_hash == md5(self.table[:96], usedforsecurity=False).digest()
                  and (m.reg_read(A0) == 0) == (self.table_hash == self.table[112:128]),
                  "partition digest comparison")
        elif pc == SELECTED:
            check(m.reg_read(A0 + 1) == 0xFFFFFFFF, "not factory")
            pos = m.reg_read(A0) + 8
            check(m.mem_read(pos, 8) == pack("<II", 0x10000, 1536000), "wrong slot")
        elif pc == VERIFIED:
            check(self.events == [("xor", True), ("digest", True)], "unverified application")
        elif pc == JUMP:
            check(m.reg_read(rv.UC_RISCV_REG_S3) == SRAM and self.cache
                  and self.pages == {0: 1, 1: 2, 255: 1} and not self.hw[BUS] & 3,
                  "wrong mappings or entry")
            check(self.translate(XIP + 32, 256) == self.raw[32:288]
                  and self.translate(XIP + 255 * PAGE + 32, 256) == self.raw[32:288]
                  and self.translate(XIP + PAGE + 32, 32) == self.raw[0x10020:0x10040],
                  "mapped descriptor, alias or identity")
        elif pc == SRAM:
            check(self.history == [MD5_RESULT, TABLE_OK, SELECTED, VERIFIED, JUMP, SRAM]
                  and m.reg_read(RA) == JUMP + 2, "unexpected SDK transfer")
            rx, = (data for _, _, _, data in self.trial.image.loads if data)
            check(m.mem_read(SRAM, PAGE) == rx.ljust(PAGE, b"\xa5"), "SDK loaded bytes")
            sp = m.reg_read(rv.UC_RISCV_REG_SP)
            check(0x40876E04 <= sp < SP and not sp % 16, "not on SDK stack")
            self.started = True
        elif pc == RESET_CALL:
            m.emu_stop()  # before reset; no reset behavior modeled

    def translate(self, addr, size):
        page, offset = divmod(addr - XIP, PAGE)
        if self.pages.get(page) == 0:
            start = offset - 0x8000
            check(self.cache and 0 <= start <= len(self.table) - size, "outside table")
            return self.table[start:start + size]
        return super().translate(addr, size)

    def read(self, m, offset, size, base):
        if self.started:
            return self.trial.read(m, offset, size, base)
        addr = base + offset
        if addr in self.hw:
            check(size == 4, "hardware read width")
            return self.hw[addr]
        return super().read(m, offset, size, base)

    def write(self, m, offset, size, value, base):
        if self.started:
            return self.trial.write(m, offset, size, value, base)
        addr = base + offset
        if addr in (*ANALOG, BUS):
            # Immediate completion, no analog effects or cache timing.
            check(size == 4, "hardware write width")
            self.hw[addr] = value
        elif addr == CONFIG:
            check(size == 4 and value == 0 and not self.cache, "unexpected MMU page size")
        else:
            super().write(m, offset, size, value, base)

    def rom(self, m, pc, size, _):
        check(not self.started, "unexpected ROM service in First Light")
        op = pc - 0x40000000
        if op not in (0x74C, 0x750, 0x754):
            return super().rom(m, pc, size, _)
        # Legacy IDF partition-table checksum only, not an authenticity check.
        sp = m.reg_read(rv.UC_RISCV_REG_SP)
        check(not sp % 16, "ROM stack")
        a, b, c = (m.reg_read(A0 + i) for i in range(3))
        if op == 0x74C:
            check(a == sp + 24 and self.md is None, "partition checksum context")
            self.md = md5(usedforsecurity=False)
        elif op == 0x750:
            check(self.md is not None and a == sp + 24 and c == 96, "partition checksum data")
            self.md.update(self.data(b, c))
        else:
            check(a == sp + 8 and b == sp + 24 and self.table_hash is None, "checksum output")
            self.table_hash = self.md.digest()
            m.mem_write(a, self.table_hash)
        m.reg_write(A0, 0)

    def start(self):
        # call_start_cpu0 has allocated 192 bytes and bootloader_init has
        # returned success. No ROM reset, early initialization or time model.
        self.m.reg_write(rv.UC_RISCV_REG_SP, SP - 192)
        self.m.emu_start(POST_INIT, 0, timeout=5_000_000, count=3_000_000)


def verify(sdk, elf):
    loader_check(sdk, elf)
    image, raw, _ = built(elf)

    def run(data=raw):
        trial = Clocked(image, sequence()[0], RESET, (OK,) * 3, PRESS + RELEASE)
        return Factory(sdk, data, trial)

    good = run()
    good.start()
    trial = good.trial
    check(good.started and not trial.prefix and trial.stop == "next sample"
          and trial.claims == 1 and not trial.active and not trial.sampled
          and trial.index == len(PRESS + RELEASE) and trial.polls == [len(OK)] * 3
          and not trial.stops, "incomplete application")
    check(trial.frames == [(0, 0, 0), (len(PRESS), 0x0C0401, 0x01040C),
                           (len(PRESS + RELEASE) - 1, 0, 0)], "unexpected button frames")

    table = run()
    table.table[112] ^= 1
    table.start()
    check(table.history == [MD5_RESULT, RESET_CALL] and not table.events, "bad partition table")
    for offset, events in ((0, []), (-33, [("xor", False)]),
                           (-1, [("xor", True), ("digest", False)])):
        bad = bytearray(raw)
        bad[offset] ^= 1
        refused = run(bytes(bad))
        refused.start()
        check(refused.history == [MD5_RESULT, TABLE_OK, SELECTED, RESET_CALL]
              and refused.events == events and not refused.started, "wrong SDK error handling")
    clock = run()
    clock.hw[I2C_CLOCK] = 0
    try:
        clock.start()
    except Rejected as exc:
        check(str(exc) == "abort or unknown CSR 0x40870226" and clock.m.reg_read(RA) == 0x4086EC94
              and clock.history == [MD5_RESULT, TABLE_OK, SELECTED, VERIFIED],
              "wrong assertion path")
    else:
        raise RuntimeError("missing SDK I2C clock assertion")
    for status, ops, lost in ((5, [("r", APB, 0)], False), (4, sequence()[0], True)):
        trial = Clocked(image, ops, RESET, lost=lost)
        stopped = Factory(sdk, raw, trial)
        stopped.start()
        check(stopped.started and trial.stop == "park" and trial.result == status
              and not trial.prefix and not trial.launched and not trial.frames
              and trial.claims == int(lost), "unsafe application handoff")
    print("SDK v5.5.7 factory -> CPU jump -> Blood: OFF/ON/OFF, four reset paths, "
          "one SDK assertion, two application refusals. Post-init RV32 only.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk_build", type=Path)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    verify(args.sdk_build, args.elf)
