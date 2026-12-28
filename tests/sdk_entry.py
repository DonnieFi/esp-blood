"""Execute the pinned second stage from its CPU entry through First Light. Offline only."""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from struct import pack

from elftools.elf.elffile import ELFFile
from firstlight_rv32 import Rejected, check, rv, uc
from loader_reference import pinned
from sdk_handoff import MD5_RESULT, POST_INIT, RESET_CALL, SELECTED, TABLE_OK
from sdk_init import (BSS, BSS_SIZE, CPU, CYCLES, DESCRIPTOR, ENTRY, PARAMS, PLL, ROUTE,
                      SLOW, SPI, SWD, SWD_LOCK, UART, XTAL, Calls, Peripherals)
from sdk_load import A0, PAGE, PC, RA, RETURN, SDK_BIN, SDK_ELF, SP, SRAM, XIP
from sdk_regions import EXEC, PROFILE, READ, WRITE, Checked, allowed
from sdk_session import (APP, BOX, DARK, DIRTY, HISTORY, LIT, PROBE, STACK, Joined, Session,
                         built, qualification)
from supervised_cpu import MATRIX
from supervised_watch import HOLD

HEADER, TG1 = 0x4087570C, 0x60009048
NORMAL_XTAL, QUIET_XTAL = 0x00280028, 0x00290029


class Entry(Checked):
    def __init__(self, sdk, raw, image, ops, grant=None, *, xtal=NORMAL_XTAL, tg1=0, stuck=None):
        self.io, self.calls = Peripherals(xtal, stuck), Calls()
        self.io.words[TG1] = tg1  # never accessed by the SDK in this profile
        self.initialized = False
        self.regions, self.blocks, self.accesses = (), set(), [0] * 3
        self.xtal, self.header_reads, self.stores = xtal, [], []
        Joined.__init__(self, sdk, raw, image, ops, grant)
        self.cache = False
        start = ELFFile(BytesIO(pinned(sdk / "bootloader/bootloader.elf", SDK_ELF)))
        section = start.get_section_by_name(".dram0.bss")
        check(start["e_entry"] == ENTRY and (section["sh_addr"], section["sh_size"]) == (BSS, BSS_SIZE),
              "unexpected SDK entry or BSS")
        self.header = bytearray(pinned(sdk / "bootloader/bootloader.bin", SDK_BIN)[:24])
        m = self.m
        # Remove the post-init harness's BSS and size preconditions. Require
        # the real SDK calls to set them again before the partition search.
        m.mem_write(BSS, b"\xa5" * BSS_SIZE)
        m.mem_write(DESCRIPTOR, b"\xa5" * 24)
        m.mem_write(UART, bytes(32))
        self.requests = CPU(m)
        for page in (SPI, 0x600A9000):
            m.mmio_map(page, 4096, self.read, page, self.write, page)
        m.hook_add(uc.UC_HOOK_CODE, self.ready, None, POST_INIT, POST_INIT)
        m.hook_add(uc.UC_HOOK_MEM_WRITE, self.store, None, HEADER, HEADER + 23)

    def store(self, m, access, addr, size, value, arg):
        self.stores.append((m.reg_read(PC), addr, size, value))

    def ready(self, m, pc, size, arg):
        check(not self.initialized and not m.reg_read(A0) and m.reg_read(rv.UC_RISCV_REG_SP) == SP - 192,
              "bootloader_init did not return cleanly")
        words = list(range(0, 24, 4))
        check(self.cache and self.pages == {255: 0} and self.header_reads == words, "early mappings")
        expected = [(0x4086F3DE, HEADER + i, 4, int.from_bytes(self.header[i:i+4], "little"))
                    for i in words]
        # bootloader_init_spi_flash replaces the speed nibble in the RAM copy.
        expected.append((0x4086BD16, HEADER + 3, 1, 0x2F))
        check(self.stores == expected and self.header[3] == 0x20 and
              m.mem_read(HEADER, 24) == self.header[:3] + b"\x2f" + self.header[4:], "early header")
        check(m.mem_read(DESCRIPTOR, 24) == pack("<6I", *PARAMS)
              and m.mem_read(UART + 24, 1) == b"\x03", "descriptor/console")
        self.io.verify()
        self.calls.verify()
        self.regions = self.requests.result()
        check(self.regions == PROFILE and self.requests.scale == [16384, 32768], "CPU configuration")
        check(allowed(self.regions, SRAM, self.end_rx - SRAM, EXEC)
              and allowed(self.regions, STACK, BOX - STACK, READ | WRITE), "application span")
        # Do not reset the post-init analog, mapping or cache state. Project
        # shared SDK values into the otherwise scripted app transcript.
        words = self.io.words
        self.hw.update({addr: words.get(addr, 0) for addr in self.hw})
        inherited = {SLOW: 0, XTAL: self.xtal, SWD: 0x12C40000, SWD_LOCK: 0,
                     0x600B1C2C: 0, 0x600B0834: 0}
        check(all(words.get(a, 0) == v for a, v in inherited.items()), "unexpected inherited words")
        # ROM matrix call for U0RXD: signal 6, constant high, non-inverted.
        inherited[ROUTE] = 0xB8
        inherited[TG1] = words[TG1]
        inherited[HOLD] = self.calls.watch[5][3] >> 1  # ROM scaling, synthetic selector zero
        check(inherited[HOLD] == 612000, "RTC request")
        self.trial.expected = [(k, a, inherited.get(a, v) if k == "r" else v)
                               for k, a, v in self.trial.expected]
        self.initialized = True

    def translate(self, addr, size):
        page, offset = divmod(addr - XIP, PAGE)
        if self.initialized:
            return super().translate(addr, size)
        check(self.cache and self.pages.get(page) == 0 and size == 4 and offset % 4 == 0
              and offset < 24, "not the bootloader header")
        self.header_reads.append(offset)
        return self.header[offset:offset + size]

    def observe(self, m, pc, size, arg):
        # Let the C6-specific instructions dispatch to CPU.custom naturally.
        if pc not in CYCLES:
            super().observe(m, pc, size, arg)

    def read(self, m, offset, size, base):
        if self.initialized:
            return super().read(m, offset, size, base)
        return self.io.read(base + offset, size)

    def write(self, m, offset, size, value, base):
        if self.initialized:
            return super().write(m, offset, size, value, base)
        self.io.write(self, base + offset, size, value)

    def rom(self, m, pc, size, arg):
        if self.initialized:
            return super().rom(m, pc, size, arg)
        self.calls.call(self, m, pc, size, arg)

    def start(self):
        self.m.reg_write(rv.UC_RISCV_REG_SP, SP)
        self.m.reg_write(RA, RETURN)
        self.m.emu_start(ENTRY, 0, timeout=6_000_000, count=50_000 if self.io.stuck else 3_000_000)


def verify(sdk, elf):
    image, raw, _ = built(elf, PROBE)
    check(sha256(raw).hexdigest() == APP, "changed image")
    s = Session().play()
    ops = s.finish()
    normal = Entry(sdk, raw, image, ops, s.input)
    bottom = normal.expect(0, [DARK, LIT, DARK], s.feeds)
    check(normal.initialized and all(normal.accesses), "incomplete path")
    print("Joined from SDK entry:", normal.io.count, "early MMIO,", normal.calls.count,
          "early ROM calls; app R/W/X blocks:", normal.accesses, "observed stack bytes:", bottom)

    # An ordinary SDK invocation does not furnish a grant.
    absent = Entry(sdk, raw, image, qualification(lp=1024) + DIRTY)
    absent.expect(15, [], 0)
    check(all(a in (0x6000A000, 0x6000A004, 0x600B0C10) for a, _ in absent.app_writes),
          "unexpected bus writes before refusal")
    flagged = Entry(sdk, raw, image, ops, s.input, xtal=QUIET_XTAL)
    flagged.expect(0, [DARK, LIT, DARK], s.feeds)
    i = ops.index(("r", TG1, 0))
    tg1 = Entry(sdk, raw, image, ops[:i + 1], s.input, tg1=1 << 14)
    tg1.expect(16, [], 0)
    check(all(a in (0x6000A000, 0x6000A004, 0x600B0C10) for a, _ in tg1.app_writes),
          "unexpected TG1 path")
    pending = Entry(sdk, raw, image, ops[:2] + [("r", MATRIX + 0x134, 1)], s.input)
    pending.start()
    check(pending.history == HISTORY and pending.trial.index == 3 and not pending.app_writes
          and not pending.mail and pending.trial.result == 8, "pending interrupt")
    print("No grant, TG1 flashboot, pending interrupt refused; flagged XTAL accepted")

    damaged = Entry(sdk, raw, image, [])
    damaged.header[12] ^= 1  # read by the SDK from synthetic flash, not the executing ELF
    damaged.start()
    check(damaged.history == [RESET_CALL] and not damaged.initialized and not damaged.started
          and not damaged.calls.watch and not damaged.events, "wrong bootloader chip")
    corrupt = Entry(sdk, raw[:-1] + bytes([raw[-1] ^ 1]), image, [])
    corrupt.start()
    check(corrupt.initialized and corrupt.history == [MD5_RESULT, TABLE_OK, SELECTED, RESET_CALL]
          and corrupt.events == [("xor", True), ("digest", False)] and not corrupt.started, "bad app")
    for addr, low, high in ((PLL, 0x408715F2, 0x408715F8), (SPI, 0x4086E80A, 0x4086E80C)):
        waiting = Entry(sdk, raw, image, [], stuck=addr)
        waiting.start()
        check(not waiting.initialized and not waiting.history and not waiting.calls.watch
              and waiting.io.polls > 1000 and low <= waiting.m.reg_read(PC) <= high,
              "stuck device did not stall the actual SDK")
    print("Two SDK rejections; PLL and SPI waits still polling at the harness limit. No physical reset.")

    # Harness controls: neither an extra ROM target nor an out-of-profile
    # SPI transaction may silently yield a successful result.
    rejected = Entry(sdk, raw, image, [])
    rejected.m.reg_write(rv.UC_RISCV_REG_SP, SP - 192)
    try:
        rejected.rom(rejected.m, 0x40000FFC, 4, None)
    except Rejected as exc:
        check("unknown early ROM" in str(exc), "wrong ROM refusal")
    else:
        raise Rejected("unexpected ROM target accepted")
    rejected.io.words[SPI + 0x20] = 0x70000000
    try:
        rejected.io.command(1 << 18)
    except Rejected as exc:
        check("unexpected SPI opcode" in str(exc), "wrong SPI refusal")
    else:
        raise Rejected("unexpected SPI opcode accepted")
    print("Unknown ROM and SPI controls rejected by the harness.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk", type=Path)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    verify(args.sdk, args.elf)
