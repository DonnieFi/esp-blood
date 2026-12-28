"""Single-core reset -> original C6 ROM loader -> Blood relay -> passive Blood app."""
import argparse
from collections import deque
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from

from c6_rom import BASE as RESET
from direct_inherited import CLOSED, READABLE, SHA, TG, changed, fields, reads
from firstlight_rv32 import END, SRAM, Rejected, check, rv, uc
from relay_capsule import seal
from relay_rv32 import BASE, BYTES, FENCE, FIRST, HEADER, LAST, SECOND, SOURCE, Inputs, Witness
from rom_flash import Flash
from rom_inherited import EXTRA, FLAGGED, GATES, Survey, slot
from rom_load import CALL, SAMPLES, AppStack, Application
from rom_main import FLASH, RA, RTC, TG0, TG1, UART, USB, Main
from rom_reset import CAUSE, PC, SP, SP0
from supervised_clock import TIMER

RAW = "31be6aca164781136947360a5c7f8ccc6e8c2e758f86e0beb12d4f6324a6b945"
BUS = "28a714c595a8caeb8c3ba0f437e4ad5e3f76c26209eb587cfe1a7c60460225dc"
ORDER = "6571733b9723183a6cbcbb3b4cb6bf51575e40c523986bd8b906f3c228be08d5"


def flash_reads():
    def words(lo, hi, pc=0x40030D18):
        return [(i, 4, pc) for i in range(lo, hi, 4)]

    return (words(0, 24)+words(0, 32)+words(32, 816, 0x4001B0BA)
            + words(816, 824)+words(824, 2152, 0x4001B0BA)
            + [(2159, 1, 0x4001AE6C)]+words(2152, 2160)+words(2160, 2192, 0x40030C38))


class Chain(Main):
    def __init__(self, rom, inputs, fill, *, opened=0, flag=False, fault=None):
        super().__init__(rom, poison=fill)
        self.inputs = inputs
        raw, self.segments = seal(inputs)
        check(sha256(raw).hexdigest() == RAW and opened in (0, 1, 2), "fixture mismatch")
        self.operations = deque((op, addr+i, offset+i, unpack_from("<I", data, i)[0])
                                for addr, offset, data in self.segments
                                for op in (b"w", b"r") for i in range(0, len(data), 4))
        self.low = SP0
        self.delivered = self.in_stage = False
        self.snapshot = None
        self.opened = opened
        m = self.m
        self.flash = Flash(m, raw, self.words, None)
        self.witness = Witness(m, inputs, fault=fault)
        self.app = Application(m, inputs.app, SHA)
        self.stack = AppStack(m, inputs.app.stack_top)
        if flag:
            check(self.io[0] == ("r", CAUSE, 1) and self.words[CAUSE] == 1, "bad reset fixture")
            self.usb = FLAGGED
            self.io[0] = ("r", CAUSE, 0x21)
            self.words[CAUSE] = 0x21
            self.app.expected, self.app.code = changed(slot(CAUSE), 0x21)
        elif opened < 2:
            self.app.expected, self.app.code = changed(slot(GATES[opened]), CLOSED)
        else:
            check(self.app.code == 60 and self.app.expected == reads()*2,
                  "passive two-sweep fixture not registered")
        for a, word in SAMPLES.items():
            self.words.setdefault(a, word)
        for page in (TIMER, *TG):
            m.mmio_map(page, 4096, self.read, page, self.write, page)
        m.hook_add(uc.UC_HOOK_CODE, self.selected_flash, None, FLASH, FLASH)
        m.hook_add(uc.UC_HOOK_CODE, self.transfer, None, CALL, CALL)
        m.hook_add(uc.UC_HOOK_BLOCK, self.sram, None, SRAM, END-1)

    def selected_flash(self, *_):
        self.selected()
        self.flash.active = True

    def rom_block(self, *args):
        check(not self.delivered, "return to ROM")
        Main.rom_block(*args)

    def rom_read(self, *args):
        check(not self.delivered, "ROM data after handoff")
        Main.rom_read(*args)

    def read(self, m, offset, size, page):
        if self.before_loader:
            return super().read(m, offset, size, page)
        addr = page+offset
        if not self.delivered:
            return self.flash.read(m, addr, size)
        check(self.stack.live and self.witness.arrived, "peripheral access in relay")
        return self.app.sample(addr, size, self.words[addr])

    def write(self, m, offset, size, value, page):
        if self.before_loader:
            return super().write(m, offset, size, value, page)
        check(not self.delivered, "peripheral write after ROM handoff")
        self.flash.write(m, page+offset, size, value)

    def memory(self, m, kind, addr, size, value, arg):
        if self.before_loader:
            return super().memory(m, kind, addr, size, value, arg)
        if self.delivered:
            check(self.witness.activated, "data before relay entry")
            return  # relay witness and then AppStack enforce all SRAM data
        if addr < 0x4087C610:
            check(size == 4 and self.operations, "unexpected ROM SRAM operand")
            op, target, offset, word = self.operations.popleft()
            pc = m.reg_read(PC)
            check(addr == target, "wrong ROM copy range or order")
            if kind == uc.UC_MEM_WRITE:
                check(op == b"w" and value == word and pc == 0x4001B0C2
                      and self.flash.reads[-1] == (offset, 4, 0x4001B0BA), "ROM store")
            else:
                check(op == b"r" and int.from_bytes(m.mem_read(addr, size), "little") == word,
                      "ROM reread")
            self.flash.record(op, addr, size, word, pc)
            return
        check(addr+size <= END, "bad ROM workspace")
        self.low = min(self.low, addr)
        for a in range(addr, addr+size):
            if kind == uc.UC_MEM_WRITE:
                self.written.add(a)
            elif a < SP0 or 0x4087F318 <= a < 0x4087F464 or 0x4087FAB0 <= a < 0x4087FCE8:
                check(a in self.written, "uninitialized ROM workspace")

    def transfer(self, m, pc, size, arg):
        check(not self.before_loader and not self.delivered and size == 2
              and m.reg_read(rv.UC_RISCV_REG_A5) == BASE, "wrong ROM call")
        check(not self.operations and self.low == 0x4087E310 and self.flash.reads == flash_reads(),
              "unfinished two-segment copy")
        check((self.flash.count, self.flash.trace.hexdigest()) == (4326, ORDER)
              and self.flash.complete() == BUS and self.delays == [0x400175F0, 0x40017600],
              "ROM stream drift")
        log = b"SPIWP:0xee\r\nmode:DIO, clock div:2\r\n"
        for addr, _, data in self.segments:
            check(m.mem_read(addr, len(data)) == data, "bad ROM bytes")
            log += f"load:{addr:#x},len:{len(data):#x}\r\n".encode()
        for port in (UART, USB):
            out = bytes(v for op, a, v, _ in self.flash.bus if op == b"w" and a == port)
            check(out == log+b"entry 0x40820000\r\n", "ROM output")
        check(self.words[RTC] == 0x13214 and self.words[RTC+4] == 200000
              and self.words[TG0] == self.words[TG1] == 0x4c000, "watchdog word drift")
        extra = {**EXTRA, **{a: READABLE if i < self.opened else CLOSED
                           for i, a in enumerate(GATES)}}
        check({a for a, *_ in fields() if a not in self.words} == extra.keys(), "input gaps")
        self.words.update(extra)
        self.snapshot = self.words.copy()
        # Guards on the simulated CPU, not changes to the instruction stream.
        m.mem_protect(BASE, 4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
        m.mem_protect(HEADER, 4096, uc.UC_PROT_READ)
        self.delivered = True

    def sram(self, m, pc, n, arg):
        check(self.delivered, "premature execution")
        if not self.in_stage:
            check(pc == BASE and m.reg_read(RA) == CALL+2 and m.reg_read(SP) == 0x4087E450
                  and m.reg_read(rv.UC_RISCV_REG_GP) == 0 and m.reg_read(rv.UC_RISCV_REG_MSTATUS) == 8
                  and m.reg_read(rv.UC_RISCV_REG_MIE) == 0
                  and m.reg_read(rv.UC_RISCV_REG_MTVEC) == 0x40001501, "relay handoff")
            self.in_stage = True
        if pc == SRAM:
            check(not self.stack.live and self.witness.entered, "unexpected application call")
            check(m.reg_read(rv.UC_RISCV_REG_MTVEC) == self.inputs.stage.sym["trap"]
                  and not (m.reg_read(rv.UC_RISCV_REG_MSTATUS) & 8)
                  and m.reg_read(rv.UC_RISCV_REG_MIE) == 0, "lost relay CPU controls")
            self.stack.live = True
        lo, length = ((SRAM, len(self.inputs.payload)-2) if self.stack.live
                      else (BASE, len(self.inputs.text)))
        check(lo <= pc < pc+n <= lo+length, "unexpected execution window")

    def observe(self, refusal=None):
        self.m.emu_start(RESET, 0, count=1_000_000, timeout=8_000_000)
        w = self.witness
        check(not self.m.query(uc.UC_QUERY_TIMEOUT) and self.in_stage and w.entered
              and self.words == self.snapshot and w.fault is None and w.arm is None, "incomplete path")
        if refusal is not None:
            check(w.result == refusal and not (w.arrived or self.stack.live or self.app.entered)
                  and not self.app.index and self.m.reg_read(PC) == BASE+40, "bad relay stop")
            return w.result
        check(w.arrived and self.stack.written and self.stack.live and w.result is None,
              "missing application")
        self.app.complete()
        return self.app.result


def compare(rom, app_path, fill, joined):
    """Observe from reset in separate runs. No register edits or entry shortcuts."""
    direct = Survey(rom, app_path, fill, opened=2)

    def record(boot):
        pcs = []
        boot.m.hook_add(uc.UC_HOOK_CODE, lambda m, pc, *_: pcs.append(pc))
        check(boot.observe() == 60, "fully readable comparison")
        return pcs

    a, b = record(direct), record(joined)
    check(len(a) == 70679 and len(b) == 248522 and a.index(SRAM) == 69689
          and b.index(BASE) == 83046 and b.index(SRAM) == 247532, "instruction count drift")
    check(b[83045] == CALL and b[247529:247533] == [FENCE, FENCE+4, FENCE+8, SRAM],
          "nonconsecutive relay transfer")
    check(a[a.index(SRAM):] == b[b.index(SRAM):] and direct.app.index == joined.app.index == 96,
          "different application path")
    check(sha256(pack(f"<{len(b)}I", *b)).hexdigest() ==
          "1188c9f3c7acf41bd89eed5308811290695b9cea8f1a1484cce4c54072a5b5ee",
          "instruction stream changed")
    print(f"fill {fill:#x}: 70679 direct, 248522 via relay, last 990 PCs identical; not cycles.")


def verify(rom, loader, app):
    inputs = Inputs(loader, app)
    for fill in (0xa5, 0x5a):
        cases = [Chain(rom, inputs, fill, flag=True)] + [
            Chain(rom, inputs, fill, opened=i) for i in range(3)]
        codes = [boot.observe() for boot in cases[:-1]]
        compare(rom, app, fill, cases[-1])
        codes.append(cases[-1].app.result)
        check(codes == [43, 48, 50, 60], "report mismatch")
        mid = FIRST+2*162
        faults = [(1, 0, HEADER, 1), (2, 0, SOURCE, 1), (3, SECOND, SRAM, 1),
                  (4, FIRST, SOURCE, 1), (5, LAST, HEADER, 1),
                  (3, mid, SRAM, 0x80000000), (4, mid, SOURCE+BYTES-4, 0x80000000),
                  (3, SECOND, SRAM+BYTES-4, 0x10000)]
        for result, *fault in faults:
            boot = Chain(rom, inputs, fill, fault=fault)
            boot.observe(result)
            check(boot.witness.writes == (0 if result < 3 else 324), "wrong copy extent")
        late = Chain(rom, inputs, fill, fault=(LAST, SRAM, 1))
        try:
            late.observe()
        except Rejected as exc:
            check(str(exc) == "destination changed after readback" and not late.app.entered
                  and late.witness.result is None, "wrong late rejection")
        else:
            raise AssertionError("observer missed changed destination")
        print(f"fill {fill:#x}: reports {codes}; {len(faults)} relay stops and one observer cut; "
              f"{len(flash_reads())} flash reads; no app or relay peripheral writes.")
    print("C6 ROM -> Blood relay -> passive Blood entry. One RV32 core per run; not hardware.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("rom", "loader", "app"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    verify(args.rom, args.loader, args.app)
