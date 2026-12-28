"""One CPU from the pinned unmodified C6 reset vector to a Duet return. No board."""
from collections import deque
from pathlib import Path
from struct import unpack_from
import sys

from c6_rom import BASE as RESET
from duet_capsule import END as PAYLOAD_END, SPLIT, TAIL, seal
from duet_confirmed import Confirmed
from duet_contract import BASE, END, LOW, RO, TOP, check, parked, rv, uc
from duet_faults import Fault
from duet_wire import Observer, packets, transcript
from firstlight_rv32 import END as SRAM_END
from rom_flash import Flash
from rom_load import CALL
from rom_main import FLASH, RTC, TG0, TG1, UART, USB, Main
from rom_relay import Chain
from rom_reset import SP0
from rom_wake import Cold, flash_reads

TRACE = (28424, "2267b31ff6c5629f1ce62dab57e954ac2bc28bd2d4fd82b5838d225f89bad53f",
         "955f4b5f121c2f4a74f49f576289e5139b6b15597b68708b0fae9b779d49e51b")


class Boot(Chain):
    """The ROM chooses boot, performs the reads and stores, and calls the app itself."""
    def __init__(self, rom, image, fill):
        Main.__init__(self, rom, poison=fill)
        self.delivered = self.entered = False
        self.lab = Observer(image)
        data, self.segments = seal(image)
        self.low = SP0
        self.operations = deque((op, addr+i, offset+i, unpack_from("<I", buf, i)[0])
                                for addr, offset, buf in self.segments
                                for op in (b"w", b"r") for i in range(0, len(buf), 4))
        m = self.m
        self.flash = Flash(m, data, self.words, None)
        m.hook_add(uc.UC_HOOK_CODE, self.selected_flash, None, FLASH, FLASH)
        m.hook_add(uc.UC_HOOK_CODE, self.transfer, None, CALL, CALL)
        m.hook_add(uc.UC_HOOK_BLOCK, self.sram, None, BASE, SRAM_END-1)
        for lo, hi in ((1, BASE-1), (SRAM_END, 0xffffffff)):
            m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.external, None, lo, hi)
        self.lab.attach(m)

    def external(self, *args):
        check(not self.delivered, "non-SRAM data access after ROM call")

    def transfer(self, m, pc, size, _):
        f = self.flash
        check(not self.before_loader and not self.delivered and size == 2
              and m.reg_read(rv.UC_RISCV_REG_A5) == BASE, "unexpected transfer")
        check(not self.operations and self.low == 0x4087e310
              and f.reads == flash_reads(SPLIT, PAYLOAD_END, TAIL), "ROM copy or flash reads")
        check((f.count, f.trace.hexdigest(), f.complete()) == TRACE
              and self.delays == [0x400175F0, 0x40017600], "ROM flash event order")
        banner = b"SPIWP:0xee\r\nmode:DIO, clock div:2\r\n"
        for addr, _, data in self.segments:
            check(m.mem_read(addr, len(data)) == data, "ROM output bytes")
            banner += f"load:{addr:#x},len:{len(data):#x}\r\n".encode()
        for port in (UART, USB):
            out = bytes(v for op, a, v, _ in f.bus if op == b"w" and a == port)
            check(out == banner + b"entry 0x40800000\r\n", "unexpected console log")
        check(self.words[RTC] == 0x13214 and self.words[RTC+4] == 200000
              and self.words[TG0] == self.words[TG1] == 0x4c000, "watchdog sample drift")
        self.snapshot = self.words.copy()
        # Observer page guards only. Never write CPU registers or preload a packet.
        m.mem_protect(BASE, SRAM_END-BASE, uc.UC_PROT_NONE)
        m.mem_protect(BASE, (len(self.lab.image.text)+4095) & ~4095, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_protect(RO, 4096, uc.UC_PROT_READ)
        m.mem_protect(LOW, END-LOW, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        self.delivered = True

    def sram(self, *args):
        # The original two-segment experiment's CPU handoff and block bounds.
        Cold.sram(self, *args)

    def memory(self, *args):
        if not self.delivered:
            return super().memory(*args)
        check(self.entered, "data before entry")
        self.lab.memory(*args)

    def observe(self, fault=None, result=0):
        m = self.m
        if fault is not None:
            fault.attach(m)
        m.emu_start(RESET, self.lab.image.sym["park"], timeout=20_000_000, count=35_000_000)
        parked(m, self.lab.image, result)
        check(self.entered and self.snapshot == self.words and self.lab.readback is None,
              "missing entry or changed device state")
        if fault is None:
            return self.lab.finish()
        fault.finish(m)
        reference = list(transcript(packets()))
        through = reference.index(("w", TOP, fault.turn))+1
        check(self.lab.events[:through] == reference[:through] and len(self.lab.polls) == fault.turn+1,
              "divergence before disturbance or wrong poll count")


def exercise(rom, image):
    cases = ((1, "length", 343, 7), (2, "held", 3, 10), (3, "held", 4, 10),
             (5, "arp", 335, 7), (7, "bit", 367, 7))
    stopped = set()
    for fill in (0x5a, 0xa5):
        run = Boot(rom, image, fill)
        depth = run.observe()
        print("reset fill", fill, "flash reads", len(run.flash.reads),
              "verified copy and reread words", sum(len(s[2])//4 for s in run.segments),
              "link events", len(run.lab.events), "stack operand span", depth)
        for t, field, seed, result in cases:
            Boot(rom, image, fill).observe(Fault(t, field, seed), result)
            stopped.add((fill, t))
    check(len(stopped) == 10, "missing ROM fault runs")
    print(len(stopped), "ROM starts stopped on the damaged turn; no subsequent publication")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), Confirmed(Path(sys.argv[2])))
