"""Real SDK initialization, including its calls back into ROM. No physical devices."""
import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack

from firstlight_rv32 import END, SRAM, check, rv, uc
from rom_board import MAPPED, STOPS, Devices
from rom_main import PC, RTC, SP, SP0, TG0, TG1
from rom_sdk import BASE, LAYOUT, TOP, SecondStage
from rom_watch import FEED, HOLD, KEY, LOCK, TKEY
from rom_watch import expected as watchdog
from sdk_entry import HEADER
from sdk_handoff import POST_INIT
from sdk_init import BSS, BSS_SIZE, CPU, PARAMS, SLOW, SWD, SWD_LOCK
from sdk_regions import PROFILE

TRACE = "c9863dffb166da7948e91171c57bfb37351c5a78171870ea8de71bfb5ed33432"
VECTORS = "581cdd904c53ff966ec97e3feeec44035d8d666239fee423cfeaf63b4acf1c33"
DESC = 0x4087FA08


class Processor(CPU):
    def custom(self, m, number, arg):
        if m.reg_read(PC) >= SRAM:
            super().custom(m, number, arg)


class Init(SecondStage):
    def __init__(self, rom, root, fill, stuck=None):
        super().__init__(rom, root, fill)
        self.done = False
        self.calls, self.stack, self.zeros = [], set(), set()
        self.events, self.accesses = sha256(), 0
        self.low_sdk = TOP
        self.devices = Devices(self, stuck)
        m = self.m
        self.cpu = Processor(m)
        for page in (0x60008000, 0x6000E000, 0x600A9000, 0x600AF000, 0x600B2000):
            m.mmio_map(page, 4096, self.read, page, self.write, page)
        m.mmio_map(MAPPED, 65536, self.devices.fetch, None, self.flash.deny, None)
        m.hook_add(uc.UC_HOOK_BLOCK, self.vector, None, BASE, BASE+4095)
        m.hook_add(uc.UC_HOOK_CODE, self.ready, None, POST_INIT, POST_INIT)

    def exception(self, m, number, arg):
        # Processor.custom handles the SDK instructions, not the ROM CSRs.
        if not self.in_init or m.reg_read(PC) < SRAM:
            super().exception(m, number, arg)

    def vector(self, m, pc, size, arg):
        if self.in_init and not self.done:
            self.calls.append(pc - BASE)

    def at_init(self, m):
        self.written.update(range(TOP-4, TOP))  # checked caller return store
        for addr, _, n, _ in LAYOUT:
            self.written.update(range(addr, addr+n))
        # Reset's initialized regions only, never .bss_slc or the interface gap.
        for lo, hi in ((SP0, 0x4087F318), (0x4087F464, 0x4087FAB0), (0x4087FCE8, END)):
            self.written.update(range(lo, hi))

    def record(self, op, addr, size, value, pc):
        self.events.update(pack("<cIBII", op, addr, size, value, pc))

    def memory(self, m, kind, addr, size, value, arg):
        if not self.in_init:
            return super().memory(m, kind, addr, size, value, arg)
        pc = m.reg_read(PC)
        store = kind == uc.UC_MEM_WRITE
        self.accesses += 1
        segment = next((a for a, _, n, _ in LAYOUT if a <= addr < addr+size <= a+n), None)
        if BSS <= addr < addr+size <= BSS+BSS_SIZE:
            if len(self.zeros) < BSS_SIZE:
                check(store and value == 0 and BASE <= pc < BASE+0x42196, "BSS used before clear")
                span = range(addr, addr+size)
                check(self.zeros.isdisjoint(span), "BSS clear overlap")
                self.zeros.update(span)
        elif 0x4087C610 <= addr < addr+size <= TOP:
            self.low_sdk = min(self.low_sdk, addr)
            if store:
                self.stack.update(range(addr, addr+size))
            elif not self.stack.issuperset(range(addr, addr+size)):
                check(addr == 0x4087E358 and size == 4 and pc == 0x4086BB9E,
                      "unexpected inherited stack access")
        elif segment is not None:
            check(not store or (addr in (0x40875784, 0x40875788) and size == 4), "SDK segment write")
        else:
            check(SP0 <= addr < addr+size <= END, "unmapped SDK data")
        if store:
            self.written.update(range(addr, addr+size))
        else:
            check(self.written.issuperset(range(addr, addr+size)), "uninitialized data")
            value = int.from_bytes(m.mem_read(addr, size), "little")
        self.record(b"w" if store else b"r", addr, size, value, pc)

    def read(self, m, offset, size, page):
        if not self.in_init:
            return super().read(m, offset, size, page)
        return self.devices.read(m, page+offset, size)

    def write(self, m, offset, size, value, page):
        if not self.in_init:
            return super().write(m, offset, size, value, page)
        self.devices.write(m, page+offset, size, value)

    def ready(self, m, pc, size, arg):
        check(not self.done and self.in_init and m.reg_read(rv.UC_RISCV_REG_A0) == 0
              and m.reg_read(SP) == TOP-192, "SDK did not return successfully")
        check(len(self.calls) == 64 and sha256(b"".join(pack("<I", pc) for pc in self.calls))
              .hexdigest() == VECTORS, "different ROM services")
        check(self.cpu.result() == PROFILE and self.cpu.scale == [16384, 32768],
              "region requests or clock scale")
        check(self.low_sdk == 0x4087E230 and len(self.zeros) == BSS_SIZE, "SDK data bounds")
        check(m.mem_read(HEADER, 24) == self.raw[:3] + b"\x2f" + self.raw[4:24]
              and m.mem_read(DESC, 24) == pack("<6I", *PARAMS), "RAM header or descriptor")
        self.devices.complete()
        seq, _ = watchdog(0, 0)
        events = [(k, a, v) for k, a, v, _ in self.devices.bus]
        start = events.index(("w", LOCK, KEY))
        check(events[start:start+len(seq)] == seq, "unexpected watchdog transitions")
        check(self.words[RTC] == 0xC007EA00 and self.words[HOLD] == 612000
              and self.words[SWD] == 0x12C40000 and self.words[SLOW] == 0
              and self.words[TG0] == 0x48000 and self.words[TG1] == 0x4C000
              and not any(self.words[a] for a in (SWD_LOCK, LOCK, FEED, TKEY)), "final state")
        check(len(events) == 2788 and self.accesses == 15358
              and self.events.hexdigest() == TRACE, "initialization trace")
        self.done = True
        self.after_init(m)

    def after_init(self, m):
        m.emu_stop()


def verify(rom, root):
    for fill in (0xA5, 0x5A):
        cpu = Init(rom, root, fill)
        cpu.run()
        check(cpu.done and cpu.m.reg_read(PC) == POST_INIT, "init not observed")
        print(f"fill {fill:#x}: {len(cpu.calls)} ROM vector entries, {cpu.accesses} SRAM accesses,"
              f" {len(cpu.devices.bus)} register events, {TOP-cpu.low_sdk} B observed stack")
    for addr, (value, pc) in STOPS.items():
        cpu = Init(rom, root, 0xA5, addr)
        cpu.run()
        check(not cpu.done and cpu.devices.suspended and cpu.m.reg_read(PC) == pc
              and cpu.devices.bus[-1024:] == [("r", addr, value, pc)] * 1024, "poll control")
        check(not any(k == "w" and a in (LOCK, FEED, RTC, HOLD, TKEY, TG0)
                      for k, a, _, _ in cpu.devices.bus), "unexpected RTC or TG0 service")
        check(len(cpu.zeros) == BSS_SIZE and cpu.words[SWD] == 0x12C40000
              and cpu.words[SWD_LOCK] == 0 and cpu.words[RTC] == 0x13214
              and cpu.words[HOLD] == 200000 and cpu.words[TG0] == cpu.words[TG1] == 0x4C000,
              "stalled after unexpected watchdog change or before BSS/SWD setup")
        print(f"stalled {addr:#x}: stopped observing after 1024 polls at {pc:#x}")
    print("TG1 flashboot still set; no measured time or hardware approval.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rom", type=Path)
    parser.add_argument("sdk", type=Path)
    args = parser.parse_args()
    verify(args.rom, args.sdk)
