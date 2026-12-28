"""In-memory C6 RAM download via the ROM's USB reads, never a host preload."""
from pathlib import Path
from struct import unpack_from
import sys

from firstlight_rv32 import SRAM, check, rv, uc
from ram_peer import ENDS, REPLIES, Peer, Plan
from ram_select import BUFFER, Download, digest, synchronized
from rom_main import BASE, PLIC, RA, RTC, TG0, TG1
from rom_reset import PC, SP

CALL = 0x40018B78
STORES = (0x40030CE6, 0x40030CEE, 0x40030CF2, 0x40030CF6, 0x40030CFA, 0x40030CFE,
          0x40030D02, 0x40030D06, 0x40030D0E)*21 + (0x40030D1E,)*7
BUS = {
    (True, 0): (3589, "7a9c314187a47f298f05c969770b0223a2a2d10186c1d64d31cf18e0e00ab280"),
    (True, 1): (3589, "2a44b67edebf9ab0c67c9a23fd30c3667be0af5e53c2cf55488306a0f0bb08f8"),
    (False, 0): (3474, "1250fd413060106de7e1956fa94d8c4685a907182dcf93e179622a5685251cc1"),
    (False, 1): (3474, "ef216146f5ce2a2357a77d24948e237097947d437b10ba58880754b821bf3e00"),
}


class Copy(Download):
    def __init__(self, rom, peer, fill, *, slc=True):
        super().__init__(rom, peer, fill, slc=slc)
        self.copied, self.called = 0, False
        self.m.hook_add(uc.UC_HOOK_CODE, self.transfer, None, CALL, CALL)

    def memory(self, m, kind, addr, size, value, arg):
        data = self.peer.plan.data
        if not self.before_main and SRAM <= addr < addr+size <= SRAM+len(data):
            check(self.peer.used == ENDS[2] and len(self.peer.consumed) == 13 and not self.called,
                  "copy not between full MEM_DATA and its acknowledgement")
            check(kind == uc.UC_MEM_WRITE and addr == SRAM+self.copied and size == 4
                  and m.reg_read(PC) == STORES[self.copied//4]
                  and unpack_from("<I", data, self.copied)[0] == value, "ROM payload store")
            self.copied += 4
            return
        super().memory(m, kind, addr, size, value, arg)

    def transfer(self, m, pc, n, _):
        check(not self.called and n == 2 and m.reg_read(rv.UC_RISCV_REG_A5) == SRAM,
              "unexpected handoff")
        synchronized(self)
        peer, data = self.peer, self.peer.plan.data
        check(peer.used == 902 and peer.chunks == [46, 26]+[64]*12+[44, 18]
              and not peer.available() and tuple(peer.consumed) == REPLIES
              and self.port.pending is None and self.port.submitted == peer.consumed,
              "incomplete transcript")
        check(self.copied == len(data) == 784 and m.mem_read(SRAM, len(data)) == data
              and m.mem_read(SRAM+784, 4096-784) == bytes([self.fill])*(4096-784),
              "unexpected payload or trailing bytes")
        check(self.shared == set(range(0x4086AD20, 0x4086AD24)) | set(range(BUFFER, BUFFER+808)),
              "incomplete ROM command workspace")
        check((len(self.bus), digest(self.bus)) == BUS[self.slc, peer.flag]
              and self.delays == [0x400175F0, 0x40017600], "ROM bus or delay drift")
        check(self.words[RTC] == 0x13214 and self.words[RTC+4] == 200000
              and self.words[TG0] == self.words[TG1] == 0x4c000, "watchdog sample drift")
        # Simulator fetch guard after the last ROM store, not silicon permissions.
        m.mem_protect(SRAM, 4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        self.called = True

    def entry(self):
        m = self.m
        check(self.called and m.reg_read(PC) == SRAM and m.reg_read(RA) == CALL+2
              and m.reg_read(SP) == 0x4087e5f0 and m.reg_read(rv.UC_RISCV_REG_GP) == 0
              and m.reg_read(rv.UC_RISCV_REG_MSTATUS) == 8
              and m.reg_read(rv.UC_RISCV_REG_MIE) == self.words[PLIC] == (2 if self.slc else 0)
              and m.reg_read(rv.UC_RISCV_REG_MTVEC) == 0x40001501, "wrong entry state")

    def observe(self):
        self.m.emu_start(BASE, SRAM, count=300000, timeout=12_000_000)
        check(not self.m.query(uc.UC_QUERY_TIMEOUT), "ROM timeout")
        self.entry()


CUTS = (0, 1, 45, 46, 47, 71, 72, 73, 81, 97,
        *(72+i*64 for i in range(1, 13)), 883, 884, 885, 901)


def incomplete(rom, plan, limit, fill, slc):
    peer = Peer(plan, limit)
    boot = Copy(rom, peer, fill, slc=slc)
    boot.m.emu_start(BASE, SRAM, count=128000, timeout=12_000_000)
    count = 4+8*(limit >= ENDS[0])+int(limit >= ENDS[1])+int(limit >= ENDS[2])
    check(not boot.m.query(uc.UC_QUERY_TIMEOUT) and not boot.called and boot.m.reg_read(PC) != SRAM
          and peer.used == limit and tuple(peer.consumed) == REPLIES[:count] and not peer.available()
          and peer.marker is None and boot.port.pending is None and not boot.port.fifo,
          "unexpected progress at cut " + str(limit))
    data = plan.data if limit >= ENDS[2] else b""
    check(boot.copied == len(data) and boot.m.mem_read(SRAM, 4096) ==
          data+bytes([fill])*(4096-len(data)), "incomplete command changed destination")
    if limit >= ENDS[0]:
        synchronized(boot)


def exercise(rom, plan):
    check(len(CUTS) == len(set(CUTS)) == 26
          and set(range(136, 884, 64)) <= set(CUTS)
          and {0, 45, 46, 71, 72, 883, 884, 885, 901} <= set(CUTS), "missing stream cut")
    called, stopped = set(), set()
    for slc in (True, False):
        for fill in (0xa5, 0x5a):
            for flag in (0, 1):
                Copy(rom, Peer(plan, flag=flag), fill, slc=slc).observe()
                called.add((slc, flag, fill))
    for limit in CUTS:
        for slc, fill in ((True, 0x5a), (False, 0xa5)):
            incomplete(rom, plan, limit, fill, slc)
            stopped.add((limit, slc, fill))
    check(len(called) == 8 and len(stopped) == 52, "transfer coverage")
    print(len(called), "ROM calls to the first instruction, 196 verified stores each;",
          len(stopped), "truncated streams without a call. No app execution required.")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), Plan(Path(sys.argv[2])))
