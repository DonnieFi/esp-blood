#!/usr/bin/env python3
"""Offline first-light receiver for an unstripped ESP32-C6 SRAM ELF.

Run: python3 tests/firstlight_rv32.py path/to/firstlight.elf
Dependencies: unicorn 2.1.4, pyelftools 0.32. No ROM, bootloader, board, or
cycle model. Only the external 80 MHz source and the scripted MMIO inputs
are supplied; the ELF runs from its entry, including all MMIO instructions.
"""
import argparse
import hashlib
import io
import json
import struct
import sys
from pathlib import Path

import elftools
import unicorn as uc
from elftools.common.exceptions import ELFError
from elftools.elf.elffile import ELFFile
from unicorn import riscv_const as rv

SRAM, END = 0x40800000, 0x40880000
RMT, MUX, GPIO, PCR = 0x60006000, 0x60090000, 0x60091000, 0x60096000
CONF, RAW, CLEAR, SYS, DIV_RST, RAM = (RMT + x for x in (0x10, 0x38, 0x44, 0x68, 0x70, 0x400))
PAD8, PAD9 = MUX + 0x24, MUX + 0x28
OUT_LOW, ENABLE, DISABLE, INPUT, ROUTE = (GPIO + x for x in (0x0C, 0x24, 0x28, 0x3C, 0x574))
CLK, SOURCE = PCR + 0x2C, PCR + 0x30
REGISTERS = {CONF, SYS, DIV_RST, RMT + 0x40, RMT + 0x58, RMT + 0x6C,
             PAD8, PAD9, ROUTE, CLK, SOURCE}
START, STOP, UPDATE = 1, 0x80, 1 << 24
RD_RESET, APB_RESET = 2, 4  # C6 RMT_CH0CONF0 write triggers, bits 1 and 2
LED, BUTTON = 1 << 8, 1 << 9
OFF, ON = (0, 0), (0x0C0401, 0x01040C)
POLL_LIMIT = 1024


class Rejected(Exception):
    """A failed observation. Negative controls must hit their intended check."""


def check(condition, reason):
    if not condition:
        raise Rejected(reason)


def receive(words, divider):
    """Decode levels and widths first, then decode MSB-first GRB to RGB."""
    check(len(words) == 50, "incomplete frame")
    check(words[49] == 0, "missing terminator")
    check(divider == 8, "wrong channel divider")
    tick_ns = divider * 1_000_000_000 // 80_000_000
    bits = 0
    for word in words[:48]:
        high = (word & 0x7FFF) * tick_ns
        low = ((word >> 16) & 0x7FFF) * tick_ns
        check(word & 0x80008000 == 0x8000, "wrong pulse polarity")
        check((high, low) in ((300, 900), (700, 600)), "wrong EC20 timing")
        bits = (bits << 1) | int(high == 700)
    latch = words[48]
    a, b = latch & 0x7FFF, (latch >> 16) & 0x7FFF
    check(not latch & 0x80008000 and a and b and (a + b) * tick_ns == 280_000,
          "wrong low latch")
    g, r, b, g2, r2, b2 = bits.to_bytes(6, "big")
    return r << 16 | g << 8 | b, r2 << 16 | g2 << 8 | b2


class Image:
    def __init__(self, path):
        data = path.read_bytes()
        self.sha = hashlib.sha256(data).hexdigest()
        elf = ELFFile(io.BytesIO(data))
        check(elf.elfclass == 32 and elf.little_endian and elf["e_machine"] == "EM_RISCV"
              and elf["e_type"] == "ET_EXEC", "expected RV32 little-endian executable")
        self.loads = []
        self.code = []
        for seg in elf.iter_segments():
            if seg["p_type"] != "PT_LOAD" or not seg["p_memsz"]:
                continue
            addr, size = seg["p_vaddr"], seg["p_memsz"]
            check(SRAM <= addr < addr + size <= END and seg["p_filesz"] <= size,
                  f"invalid SRAM load at {addr:#x}")
            payload = seg.data()
            check(len(payload) == seg["p_filesz"], "truncated ELF segment")
            flags = seg["p_flags"]
            check(addr % 4096 == 0, "expected page-aligned SRAM segments")
            check(flags in (5, 6), "expected RX code or RW stack")
            if flags == 5:
                check(len(payload) == size, "zero-filled executable memory")
                self.code.append((addr, addr + len(payload)))
                prot = uc.UC_PROT_READ | uc.UC_PROT_EXEC
            else:
                check(not payload and size == 16384, "expected zero-fill stack only")
                self.stack_top = addr + size
                prot = uc.UC_PROT_READ | uc.UC_PROT_WRITE
            self.loads.append((addr, size, prot, payload))
        check(len(self.code) == 1 and len(self.loads) == 2, "expected one code and one stack segment")
        table = elf.get_section_by_name(".symtab")
        check(table is not None, "missing ELF symbol table")
        self.sym = {s.name: s["st_value"] for s in table.iter_symbols()
                    if s["st_shndx"] != "SHN_UNDEF"}
        for name in ("_start", "esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
            check(name in self.sym and any(lo <= self.sym[name] < hi for lo, hi in self.code),
                  f"missing executable symbol: {name}")
        self.entry = elf["e_entry"]
        check(self.entry == self.sym["_start"], "entry is not _start")
        check(self.stack_top == self.sym.get("__stack_top") and self.stack_top % 16 == 0,
              "invalid stack top")


class Trial:
    def __init__(self, image, samples, *, fault=None, fault_at=0, ready=3, mutation=None):
        self.image, self.samples = image, samples
        self.fault, self.fault_at, self.ready = fault, fault_at, ready
        self.mutation, self.injected = mutation, False
        self.regs = dict.fromkeys(REGISTERS, 0)
        self.enabled = self.disabled = self.config = 0
        self.resets = 0
        self.ram = {}
        self.expected = OFF
        self.index = 0
        self.frames, self.polls = [], []
        self.active = self.aborted = self.entered = False
        self.raw = 0
        self.result = None
        self.primitive = None
        self.stop = None

    def boundary(self, m, pc, size, name):
        # Observe real function entries. Never set PC, SP, arguments or returns.
        check(self.primitive is None, "MMIO primitive did not access its register")
        if name in ("esp_app_main", "park"):
            check(m.reg_read(rv.UC_RISCV_REG_SP) == self.image.stack_top, "wrong stack pointer")
        if name == "esp_app_main":
            check(not self.entered, "repeated app entry")
            self.entered = True
        elif name == "park":
            check(self.entered, "park before app")
            self.result = m.reg_read(rv.UC_RISCV_REG_A0) & 0xFF
            self.stop = "park"
            m.emu_stop()
        else:
            check(self.entered, "MMIO before app")
            self.primitive = (name, m.reg_read(rv.UC_RISCV_REG_A0))

    def access(self, addr, size, name):
        check(size == 4 and addr % 4 == 0, f"non-word MMIO at {addr:#x}")
        check(self.primitive == (name, addr), f"unexpected MMIO primitive at {addr:#x}")
        self.primitive = None

    def pins(self):
        check(self.enabled == LED and self.disabled & BUTTON, "GPIO8/9 output enables")
        check(self.regs[PAD8] & 0x7000 == 0x1000, "GPIO8 mux")
        check(self.regs[PAD9] & 0x7380 == 0x1300, "GPIO9 input/pull-up")
        check(self.regs[ROUTE] & 0x7FF == 0x247, "missing GPIO8 RMT route")

    def start(self):
        check(not self.active and not self.aborted, "overlapping or extra TX_START")
        check(self.expected is not None, "TX without button transition")
        self.pins()
        check(self.regs[CLK] & 3 == 1, "RMT clock gated or held in reset")
        check(self.regs[SOURCE] & 0x7FFFFF == 0x500000, "not undivided F80M")
        check(self.regs[SYS] & 0x8000000F == 0x8000000B, "RMT RAM/clock configuration")
        check(self.regs[DIV_RST] & 1, "divider not reset")
        cfg = self.config
        check((cfg >> 16) & 7 == 2 and (cfg >> 5) & 3 == 2, "RMT blocks/idle")
        check(not cfg & ((1 << 21) | (1 << 3) | (1 << 4)), "carrier/continuous/wrap")
        check(len(self.ram) == 50, "incomplete frame")
        rgb = receive([self.ram[i] for i in range(50)], (cfg >> 8) & 255)
        check(rgb == self.expected, "wrong GRB colors")
        check(not self.raw & 0x11, "stale TX interrupt")
        self.frames.append((self.index, *rgb))
        self.polls.append(0)
        self.ram.clear()
        self.resets = 0  # No reusing a reset assertion from a previous frame.
        self.active = True
        self.expected = None

    def failing(self):
        return self.fault is not None and len(self.frames) == self.fault_at + 1

    def read(self, m, offset, size, base):
        addr = base + offset
        self.access(addr, size, "esp_mmio_read32")
        if addr == INPUT:
            check(not self.active and not self.aborted, "sample during/after failed TX")
            check(self.expected is None and not self.ram, "missing TX_START before sample")
            self.pins()
            if self.index == len(self.samples):
                self.stop = "next sample"
                m.emu_stop()
                return BUTTON
            previous = self.index > 0 and self.samples[self.index - 1]
            held = self.samples[self.index]
            self.index += 1
            if held != previous:
                self.expected = ON if held else OFF
            # Non-button input bits change independently of the strap.
            return (0x15555 & ~BUTTON if self.index % 2 else 0) | (0 if held else BUTTON)
        if addr == RAW:
            if self.active and not self.aborted:
                self.polls[-1] += 1
                check(self.polls[-1] <= POLL_LIMIT, "exceeded 1024 RMT polls")
                if self.failing():
                    self.raw = {"timeout": 0, "error": 0x10, "error+done": 0x11}[self.fault]
                elif self.polls[-1] == self.ready:
                    self.raw = 1
                    self.active = False
            return self.raw
        if RAM <= addr < RAM + 200:
            return self.ram.get(offset // 4 - 0x100, 0)
        check(addr in REGISTERS, f"unmodelled read at {addr:#x}")
        return self.regs[addr]

    def write(self, m, offset, size, value, base):
        addr = base + offset
        self.access(addr, size, "esp_mmio_write32")
        if RAM <= addr < RAM + 200:
            check(not self.active and not self.aborted, "RAM write during/after failed TX")
            # Check the program's reset protocol, not an analog model of RMT.
            check(self.resets & RD_RESET, "missing transmitter pointer reset")
            check(self.resets & APB_RESET, "missing APB pointer reset")
            i = (addr - RAM) // 4
            # Corrupt actual stores at the device boundary, never the expected data.
            if self.mutation == "timing" and i == 0:
                value ^= 1
                self.injected = True
            elif self.mutation == "color" and i == 0:
                value ^= 0x00098003 ^ 0x00068007
                self.injected = True
            elif self.mutation == "latch" and i == 48:
                value ^= 1
                self.injected = True
            elif self.mutation == "terminator" and i == 49:
                value |= 1
                self.injected = True
            self.ram[i] = value
        elif addr == ENABLE:
            check(not value & BUTTON, "GPIO9 driven")
            check(not value & ~LED, "unexpected GPIO output")
            self.enabled |= value
        elif addr == DISABLE:
            self.disabled |= value
            self.enabled &= ~value
        elif addr == OUT_LOW:
            check(not value & ~LED, "unexpected GPIO output latch")
        elif addr == CLEAR:
            self.raw &= ~value
        elif addr == CONF:
            if self.frames and self.mutation in ("rd_reset", "apb_reset"):
                drop = RD_RESET if self.mutation == "rd_reset" else APB_RESET
                if value & drop:
                    self.injected = True
                    value &= ~drop
            self.resets |= value & (RD_RESET | APB_RESET)
            self.regs[addr] = value & ~(UPDATE | STOP | 7)  # command bits self-clear
            if value & UPDATE:
                self.config = self.regs[addr]
            if value & STOP and self.active:
                check(self.failing() and self.polls[-1], "premature TX_STOP")
                self.aborted = True
            if value & START:
                if self.mutation == "start":
                    self.injected = True
                else:
                    self.start()
        elif addr == ROUTE and self.mutation == "route":
            self.injected = True
        else:
            check(addr in REGISTERS, f"unmodelled write at {addr:#x}")
            self.regs[addr] = value

    def run(self):
        m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
        # Only map the load segments. Enforce permissions instead of masking
        # bad linker flags or letting a stray stack use the gap between them.
        for addr, size, prot, data in self.image.loads:
            m.mem_map(addr, (size + 4095) & ~4095, prot)
            if data:
                m.mem_write(addr, data)
        for base in (RMT, GPIO, MUX, PCR):
            m.mmio_map(base, 4096, self.read, base, self.write, base)
        for name in ("esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
            pc = self.image.sym[name]
            m.hook_add(uc.UC_HOOK_CODE, self.boundary, name, begin=pc, end=pc)
        # Unmapped, non-executable and unmodelled accesses fail; a runaway
        # or early exit cannot substitute for reaching the expected boundary.
        try:
            m.emu_start(self.image.entry, 0, timeout=2_000_000, count=1_000_000)
        except uc.UcError as exc:
            raise Rejected(f"RV32 fault at {m.reg_read(rv.UC_RISCV_REG_PC):#x}: {exc}") from exc
        check(self.stop, f"execution limit/exit at {m.reg_read(rv.UC_RISCV_REG_PC):#x}")
        if self.fault:
            check(self.stop == "park" and self.failing() and self.aborted, "missing TX abort/park")
            check(self.result != 0, "reported TX failure as success")
            wanted = POLL_LIMIT if self.fault == "timeout" else 1
            check(self.polls[-1] == wanted, f"expected {wanted} fault polls, got {self.polls[-1]}")
        else:
            check(self.stop == "next sample", "unexpected park")
        return dict(samples=self.index, stop=self.stop, result=self.result, polls=self.polls,
                    starts=[[i, f"{l:06x}", f"{r:06x}"] for i, l, r in self.frames],
                    aborted=self.aborted)


def verify(path):
    image = Image(path)
    idle, held = (False,) * 6, (True,) * 6
    twice = (False, False, True, True, False, False, True, True, True, False, False)
    cases = {}
    for label, samples, options in (
        ("idle", idle, {}), ("held_at_entry", held, {}), ("two_presses", twice, {}),
        ("last_poll", idle, dict(ready=POLL_LIMIT)),
        ("initial_timeout", idle, dict(fault="timeout")),
        ("initial_error", idle, dict(fault="error")),
        ("press_timeout", twice, dict(fault="timeout", fault_at=1)),
        ("press_error", twice, dict(fault="error", fault_at=1)),
        ("release_error_and_done", twice, dict(fault="error+done", fault_at=2)),
    ):
        try:
            cases[label] = Trial(image, samples, **options).run()
        except Rejected as exc:
            raise Rejected(f"{label}: {exc}") from exc
    controls = {}
    for mutation, reason in (("timing", "wrong EC20 timing"), ("color", "wrong GRB colors"),
                             ("latch", "wrong low latch"), ("terminator", "missing terminator"),
                             ("route", "missing GPIO8 RMT route"), ("start", "unexpected park"),
                             ("rd_reset", "missing transmitter pointer reset"),
                             ("apb_reset", "missing APB pointer reset")):
        trial = Trial(image, twice, mutation=mutation)
        try:
            trial.run()
        except Rejected as exc:
            check(trial.injected and str(exc) == reason, f"{mutation}: unexpected failure: {exc}")
            controls[mutation] = reason
        else:
            raise Rejected(f"accepted negative control: {mutation}")
    return dict(offline_simulation=True, elf_sha256=image.sha, unicorn=uc.__version__,
                pyelftools=elftools.__version__, pulse_ns=[[300, 900], [700, 600]],
                explicit_low_us=280, cases=cases, rejected_controls=controls)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.elf), indent=2))
    except (Rejected, OSError, ELFError, struct.error, uc.UcError) as exc:
        parser.exit(1, f"firstlight RV32 verification failed: {exc}\n")


if __name__ == "__main__":
    main()
