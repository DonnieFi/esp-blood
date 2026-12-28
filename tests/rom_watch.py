"""Run a saved v5.5.7 SDK watchdog function through the original C6 ROM HAL."""
import argparse
from io import BytesIO
from pathlib import Path

from elftools.elf.elffile import ELFFile
from c6_rom import BASE, install, symbol
from direct_arrival import CLEAR, MATCH, SHA as ARRIVAL
from direct_capsule import load
from direct_owned import ELF as OWNED, prior
from supervised_cpu import Trace
from supervised_watch import audit
from firstlight_rv32 import END, SRAM, check, rv, uc
from loader_reference import pinned
from sdk_load import PC, RA, RETURN, SDK_BIN, SDK_ELF, SP, load_sdk

CFG, TG, SLOW, DELAY = 0x600B1C00, 0x60008048, 0x600B0400, 0x600B0834
LOCK, FEED, HOLD = CFG + 24, CFG + 20, CFG + 4
TKEY, KEY = TG + 28, 0x50D83AA1
STACK = rv.UC_RISCV_REG_SP


class Registers:
    def __init__(self, source, selector):
        self.bus = []
        self.words = {
            CFG: 0x13214, HOLD: 200000, LOCK: 0, FEED: 0, CFG + 0x2C: 0, CFG + 0x30: 0,
            SLOW: source, DELAY: selector << 16, TG: 0x4C000, TKEY: KEY,
        }

    def read(self, m, offset, size, page):
        addr = offset + page
        check(size == 4 and addr in self.words, f"unexpected read {addr:#x}")
        word = self.words[addr]
        self.bus.append(("r", addr, word))
        return word

    def write(self, m, offset, size, value, page):
        addr = offset + page
        check(size == 4 and addr in self.words and addr not in (SLOW, DELAY), "unexpected write")
        if addr not in (LOCK, TKEY):
            check(self.words[TKEY if addr == TG else LOCK] == KEY, "locked write")
        self.bus.append(("w", addr, value))
        if addr not in (FEED, CFG + 0x30):
            self.words[addr] = value if addr != TG else value & ~(1 << 22)


def run(sdk, rom, source, selector):
    m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
    m.mem_map(SRAM, END - SRAM)
    m.mem_write(SRAM, b"\xa5" * (END - SRAM))
    loader = ELFFile(BytesIO(pinned(sdk / "bootloader/bootloader.elf", SDK_ELF)))
    load_sdk(m, loader, pinned(sdk / "bootloader/bootloader.bin", SDK_BIN))
    vendor = install(m, rom)
    check(symbol(vendor, "wdt_hal_enable") == 0x40020EEC, "ROM HAL location")
    regs = Registers(source, selector)
    for page in (SLOW & ~4095, CFG & ~4095, TG & ~4095):
        m.mmio_map(page, 4096, regs.read, page, regs.write, page)
    calls = []
    m.hook_add(uc.UC_HOOK_CODE, lambda m, pc, size, arg: calls.append(pc - BASE),
               None, BASE, BASE + 0xFFF)
    m.reg_write(STACK, SP)
    m.reg_write(RA, RETURN)
    m.emu_start(symbol(loader, "bootloader_config_wdt"), RETURN, count=4000, timeout=2000000)
    check(m.reg_read(PC) == RETURN and m.reg_read(STACK) == SP
          and not m.query(uc.UC_QUERY_TIMEOUT), "missing return")
    return regs, calls


def expected(source, selector):
    period = 9 * (136000 if source == 0 else 32768)
    scaled = period // (2 << selector)
    seq = [("w", LOCK, KEY), ("r", CFG, 0x13214), ("w", CFG, 0x12214), ("w", LOCK, 0),
           ("w", LOCK, KEY)]
    config = 0x12214

    def change(value):
        nonlocal config
        seq.extend([("r", CFG, config), ("w", CFG, value)])
        config = value

    for value in [0x12214] * 5 + [0x12200] * 2:
        change(value)
    seq.extend([("r", CFG + 0x30, 0), ("w", CFG + 0x30, 1 << 31),
                ("r", CFG + 0x2C, 0), ("w", CFG + 0x2C, 0)])
    for value in (0x12A00, 0x12A00, 0x72A00, 0x7EA00):
        change(value)
    seq.extend([("w", LOCK, 0), ("r", SLOW, source), ("w", LOCK, KEY)])
    change(config | (4 << 28))
    seq.extend([("r", DELAY, selector << 16), ("w", HOLD, scaled),
                ("r", FEED, 0), ("w", FEED, 1 << 31)])
    change(config | (1 << 31))
    seq.extend([("w", LOCK, 0), ("w", TKEY, KEY), ("r", TG, 0x4C000), ("w", TG, 0x48000),
                ("r", TG, 0x48000), ("w", TG, 0x448000), ("w", TKEY, 0)])
    return seq, period


def project(image, ops, words, last, code):
    # Project selected *final* words onto an otherwise synthetic app fixture.
    # No claim that one instruction stream joined these separate executions.
    trace = []
    for op, addr, value in ops:
        trace.append((op, addr, words.get(addr, value)))
        if addr == last:
            break
    check(last is None or trace[-1][1] == last, "missing boundary")
    Trace(image, trace).run(code)


def verify(sdk, rom, arrival, owned):
    reader, _, _ = load(arrival, ARRIVAL)
    writer, _, _ = load(owned, OWNED)
    for source in range(4):
        for selector in range(4):
            regs, calls = run(sdk, rom, source, selector)
            bus, period = expected(source, selector)
            check(calls == [0x3A0, 0x3B8, 0x3A4, 0x394, 0x3A0, 0x39C, 0x3A8, 0x3A4,
                            0x3A0, 0x3B8, 0x3A4] and regs.bus == bus, "HAL request drift")
            words = regs.words
            check(words[LOCK] == words[TKEY] == 0 and words[HOLD] * (2 << selector) == period
                  and words[CFG] == 0xC007EA00 and words[TG] == 0x48000, "final profile")
            check(all(addr != TG + 0x1000 for _, addr, _ in regs.bus), "TG1 accessed")
            # Refuse non-RC sources. With RC, the active configuration is an
            # observation candidate, not permission for the inactive-only app.
            project(writer, prior(selector), words, SLOW if source else CFG, 34)
            if source:
                project(reader, audit(selector), words, SLOW, 16)
            else:
                project(reader, (audit(selector) + CLEAR) * 2, words, None, MATCH)
                group1 = TG + 0x1000
                project(reader, audit(selector), {**words, group1: 0x4C000}, group1, 16)
    print("16 SDK-to-ROM executions, each 11 calls and 49 bus events;"
          " 4 passive matches, 16 passive refusals, 16 direct-start refusals.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sdk", "rom", "arrival", "owned"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    verify(args.sdk, args.rom, args.arrival, args.owned)
