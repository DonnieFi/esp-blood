"""Observe each word of a high Blood relay and its real call to the passive entry."""
import argparse
from pathlib import Path
from struct import pack, unpack_from
from zlib import crc32

from direct_inherited import SHA
from firstlight_rv32 import END, SRAM, Image, Rejected, check, rv, uc
from relay_contract import BASE, relay
from rom_reset import PC, SP
from startup import verify as startup
from supervised_cpu import core

HEADER, SOURCE = BASE + 4096, BASE + 4096 + 32
FENCE, TOP = BASE + 0x13c, BASE + 65536
R, W = uc.UC_MEM_READ, uc.UC_MEM_WRITE
WORDS = 324
BYTES = WORDS*4
OFFSETS = range(0, BYTES, 4)
LAYOUT = [(R, HEADER+i) for i in range(0, 32, 4)] + [(R, SOURCE+BYTES-4)]
ORIGINAL = [(R, SOURCE+i) for i in OFFSETS]
COPY = [op for i in OFFSETS for op in ((R, SOURCE+i), (W, SRAM+i))]
COMPARE = [op for i in OFFSETS for op in ((R, SRAM+i), (R, SOURCE+i))]
OPS = LAYOUT + ORIGINAL + COPY + COMPARE + LAYOUT
FIRST = len(LAYOUT)+len(ORIGINAL)
SECOND = FIRST+len(COPY)
LAST = SECOND+len(COMPARE)


class Inputs:
    """Independent fixture from an approved application ELF, not from a board."""
    def __init__(self, loader, app):
        self.stage, self.app = relay(loader), Image(app)
        check(self.app.sha == SHA and self.app.entry == SRAM and self.app.stack_top == SRAM+65536,
              "unexpected application")
        self.text = self.stage.loads[0][3]
        self.payload = self.app.loads[0][3] + bytes(2)
        check(len(self.text) == 782 and len(self.payload) == BYTES
              and crc32(self.payload) == 0x3453021d, "bad source")
        self.block = pack("<4s7I", b"BLS1", 32, SRAM, SRAM, 1294, BYTES, crc32(self.payload), 0)
        self.block += self.payload


class Witness:
    """Observe only the relay. Before entry the ROM may be the SRAM owner."""
    def __init__(self, m, inputs, *, fault=None, pause=None, stop_on_call=False):
        self.inputs = inputs
        self.fault, self.pause, self.stop_on_call = fault, pause, stop_on_call
        self.words = {HEADER+i: unpack_from("<I", inputs.block, i)[0]
                      for i in range(0, len(inputs.block), 4)}
        self.written, self.low, self.index = set(), TOP, 0
        self.activated = self.arrived = self.entered = self.paused = False
        self.arm = self.result = None
        self.route = []
        self.writes = 0
        m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, self.memory, None, SRAM, END-1)
        sym = inputs.stage.sym
        for name in ("_start", "esp_app_main", "esp_mmio_read32", "esp_mmio_write32", "park"):
            m.hook_add(uc.UC_HOOK_CODE, self.boundary, name, sym[name], sym[name])
        for addr in (FENCE, FENCE+4, FENCE+8, FENCE+12, SRAM):
            m.hook_add(uc.UC_HOOK_CODE, self.transfer, None, addr, addr)

    def boundary(self, m, pc, size, key):
        check(not self.arrived and self.arm is None, "unexpected relay reentry")
        if key == "_start":
            check(not self.activated and m.mem_read(HEADER, len(self.inputs.block)) == self.inputs.block,
                  "missing source")
            self.activated = True
        elif key == "esp_app_main":
            check(self.activated and not self.entered and m.reg_read(SP) == TOP
                  and m.reg_read(rv.UC_RISCV_REG_MTVEC) == self.inputs.stage.sym["trap"]
                  and m.reg_read(rv.UC_RISCV_REG_MIE) == 0
                  and not m.reg_read(rv.UC_RISCV_REG_MSTATUS) & 8, "unsafe relay startup")
            self.entered = True
        elif key == "park":
            check(self.entered and not self.route and m.reg_read(SP) == TOP, "unsafe refusal")
            self.result = m.reg_read(rv.UC_RISCV_REG_A0)
            m.emu_stop()
        else:
            check(self.entered and not self.route, "access outside relay policy")
            if self.index == self.pause:
                self.paused = True
                m.emu_stop()
                return
            if self.fault and self.fault[0] == self.index:
                _, addr, mask = self.fault
                self.words[addr] ^= mask
                m.mem_write(addr, pack("<I", self.words[addr]))  # host fault, never a CPU write
                self.fault = None
            self.arm = (R if key == "esp_mmio_read32" else W, m.reg_read(rv.UC_RISCV_REG_A0))

    def memory(self, m, kind, addr, size, value, arg):
        if not self.activated or self.arrived:
            return
        if TOP-16384 <= addr < addr+size <= TOP:
            check(self.entered and self.arm is None and not self.route, "misplaced stack access")
            self.low = min(self.low, addr)
            if kind == W:
                self.written.update(range(addr, addr+size))
            else:
                check(self.written.issuperset(range(addr, addr+size)), "dirty relay stack")
            return
        check(self.index < len(OPS) and size == 4 and self.arm == (kind, addr) == OPS[self.index],
              "bad relay access")
        if kind == W:
            check(value == self.words[SOURCE+(addr-SRAM)], "wrong copied word")
            self.words[addr] = value
            self.writes += 1
        else:
            check(m.mem_read(addr, 4) == pack("<I", self.words[addr]), "wrong sampled word")
        self.index += 1
        self.arm = None

    def transfer(self, m, pc, size, arg):
        check(self.entered and self.index == len(OPS) and self.arm is None
              and self.fault is None and not self.arrived, "transfer before verification")
        self.route.append(pc)
        order = [FENCE, FENCE+4, FENCE+8, SRAM]
        check(self.route == order[:len(self.route)], "wrong transfer route")
        if pc == FENCE+4:  # the real fence.i retired
            check(self.writes == WORDS and m.mem_read(SRAM, BYTES) == self.inputs.payload,
                  "destination changed after readback")
            check(m.mem_read(HEADER, len(self.inputs.block)) == self.inputs.block, "source moved")
            m.mem_protect(SRAM, 4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)  # observation guard
        if pc == SRAM:
            check(m.reg_read(rv.UC_RISCV_REG_RA) == FENCE+12 and m.reg_read(SP) == TOP-32,
                  "wrong payload entry")
            self.arrived = True
            if self.stop_on_call:
                m.emu_stop()


def exercise(inputs, fault=None, *, fill=0xa5, pause=None):
    m = core(inputs.stage)  # bad initial SP and interrupt state; no peripherals mapped
    m.mem_map(HEADER, 4096, uc.UC_PROT_READ)
    m.mem_write(HEADER, inputs.block)
    m.mem_map(SRAM, 4096, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
    m.mem_write(SRAM, bytes([fill])*4096)
    m.mem_write(TOP-16384, bytes([fill])*16384)
    seen = Witness(m, inputs, fault=fault, pause=pause, stop_on_call=True)
    m.emu_start(BASE, 0, count=500000, timeout=3_000_000)
    check(not m.query(uc.UC_QUERY_TIMEOUT) and seen.fault is None and seen.arm is None
          and m.mem_read(SRAM+BYTES, 4096-BYTES) == bytes([fill])*(4096-BYTES),
          "timeout, missed injection or destination overrun")
    if pause is not None:
        check(seen.paused and not seen.arrived and not seen.route, "trap injection site")
        startup.fault(m, inputs.stage, 5, m.reg_read(rv.UC_RISCV_REG_A0))
    elif fault is None:
        check(seen.arrived and m.reg_read(PC) == SRAM and seen.result is None, "no handoff")
    else:
        check(not seen.arrived and seen.result is not None and m.reg_read(PC) == BASE+40,
              "no refusal")
    return seen


def verify(inputs):
    for fill in (0xa5, 0x5a):
        seen = exercise(inputs, fill=fill)
        print(f"fill {fill:#x}: {seen.index} SRAM word operations, {seen.writes} copied,"
              f" {TOP-seen.low} stack bytes, real call to {SRAM:#x}.")
    failures = [0]*5

    def refuse(at, addr, mask, result, index, writes):
        run = exercise(inputs, (at, addr, mask))
        check((run.result, run.index, run.writes) == (result, index, writes), "wrong refusal point")
        failures[result-1] += 1

    for i, (_, addr) in enumerate(LAYOUT):
        for bit in range(0 if i < 8 else 16, 32):
            refuse(0, addr, 1 << bit, 1, i+1, 0)
            refuse(LAST, addr, 1 << bit, 5, LAST+i+1, WORDS)
    for n in range(WORDS):
        # One cycling bit per word; padding is a separate layout check.
        mask = 1 << (n % (16 if n == WORDS-1 else 32))
        refuse(0, SOURCE+4*n, mask, 2, FIRST, 0)
        refuse(FIRST, SOURCE+4*n, mask, 4, LAST, WORDS)
        for window in (SOURCE, SRAM):
            refuse(SECOND, window+4*n, mask, 3, SECOND+2*(n+1), WORDS)
    check(failures == [272, 324, 648, 324, 272], "missing fault class")

    for at in (0, FIRST+1, SECOND, LAST):
        exercise(inputs, pause=at)
    for addr, message in ((SRAM, "destination changed after readback"), (SOURCE, "source moved")):
        try:
            exercise(inputs, (LAST, addr, 1))
        except Rejected as exc:
            check(str(exc) == message, "wrong late fault guard")
        else:
            raise AssertionError("observer missed late change")
    print(f"Firmware stops 1..5: {failures}; four supplied traps; two observer-only rejections.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("loader", type=Path)
    parser.add_argument("app", type=Path)
    args = parser.parse_args()
    verify(Inputs(args.loader, args.app))
