"""Capture the C6 SDK's CPU memory requests, then check observed First Light accesses."""
import argparse
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path

from firstlight_rv32 import Rejected, check, rv, uc
from sdk_load import Loader, PC, RA, RETURN, SP, SRAM
from sdk_session import BOX, DARK, LIT, PROBE, STACK, Joined, Session, built

REGION = 0x4086C0F4
DEBUG = 0x4087185A
READ, WRITE, EXEC = 1, 2, 4


@dataclass(frozen=True)
class Span:
    start: int
    stop: int
    permissions: int
    locked: bool


# v5.5.7 esp_hw_support/port/esp32c6/cpu_region_protect.c, BOOTLOADER_BUILD,
# debugger absent. These are requested attributes, not CSR readback on a C6.
PROFILE = (
    Span(0x20000000, 0x30000000, 7, True),
    Span(0x40000000, 0x40050000, 5, True),
    Span(0x40800000, 0x40880000, 7, False),
    Span(0x42000000, 0x43000000, 5, False),
    Span(0x50000000, 0x50004000, 7, False),
    Span(0x60000000, 0x60100000, 3, True),
)


class Requests:
    """Observe standard PMP instructions. Model only C6's 32 PMA assignments.

    Unicorn 2.1.4 reports the custom CSR exception *after* advancing
    to the next PC. Require that behavior, a write-only operation, no
    destination and the exact register set. No PC writes or code patch.
    """
    def __init__(self, m):
        self.pending = self.old = None
        self.pma = {}
        self.bounds = {}
        self.words = [0] * 4
        self.calls = self.operations = 0
        m.hook_add(uc.UC_HOOK_CODE, self.observe, None, REGION, REGION + 419)
        m.hook_add(uc.UC_HOOK_CODE, self.debug, None, DEBUG, DEBUG)
        m.hook_add(uc.UC_HOOK_INTR, self.custom)

    def debug(self, *args):
        self.calls += 1

    def custom(self, m, number, _):
        check(number == 2 and self.pending is not None, "unknown CPU exception")
        pc, csr, value = self.pending
        check(m.reg_read(PC) == pc + 4 and csr not in self.pma, "unexpected PMA dispatch")
        self.pma[csr] = value
        self.pending = None

    def observe(self, m, pc, size, _):
        check(self.pending is None, "custom request not observed")
        if self.old is not None:
            dest, expected = self.old
            check(m.reg_read(dest) == expected, "unexpected inherited PMP state")
            self.old = None
        word = int.from_bytes(m.mem_read(pc, size), "little")
        if word & 127 != 0x73:
            return
        check(size == 4, "CSR width")
        op, csr = (word >> 12) & 7, word >> 20
        dst, src = (word >> 7) & 31, (word >> 15) & 31
        value = src if op >= 4 else m.reg_read(rv.UC_RISCV_REG_X0 + src)
        if 0xBC0 <= csr < 0xBE0:
            check(op in (1, 5) and not dst, "not a PMA assignment")
            self.pending = pc, csr, value
            return
        self.operations += 1
        if 0x3B0 <= csr < 0x3C0:
            idx = csr - 0x3B0
            check(op == 1 and not dst and idx not in self.bounds, "PMP address write")
            self.bounds[idx] = value
        else:
            check(0x3A0 <= csr < 0x3A4 and op in (2, 6) and dst, "unknown protection operation")
            i = csr - 0x3A0
            self.old = rv.UC_RISCV_REG_X0 + dst, self.words[i]
            check(not self.words[i] & value, "overlapping PMP writes")
            self.words[i] |= value

    def result(self):
        check(self.calls == 1 and self.operations == 14 and self.old is None
              and self.pending is None and len(self.pma) == 32, "incomplete region requests")
        # Locked top-of-range deny entries alternate with inactive boundaries.
        # The final shifted upper bound is the SDK's UINT32_MAX >> 2.
        holes = []
        last = 0
        for i in range(16):
            config = self.pma[0xBC0 + i]
            end = self.pma[0xBD0 + i] << 2
            if i >= 13:
                check(not config and not end, "unexpected PMA tail")
                continue
            check(config == (0x20000001 if i % 2 else 0x60000001) and last < end, "PMA shape")
            if not i % 2:
                holes.append((last, end))
            last = end
        check(holes == list(zip([0] + [s.stop for s in PROFILE],
                                [s.start for s in PROFILE] + [0xFFFFFFFC])), "PMA gap mismatch")
        regions = []
        check(sorted(self.bounds) == [0, 1, 2, 5, 8, 11, 15], "PMP slot set")
        for i in range(16):
            byte = (self.words[i // 4] >> (8 * (i % 4))) & 255
            addr = self.bounds.get(i, 0)
            mode = (byte >> 3) & 3
            if not mode:
                check(byte == (128 if i == 1 else 0), "unexpected OFF entry")
                continue
            check(not (byte & 0x60), "reserved PMP bits")
            if mode == 1:
                low, high = self.bounds[i - 1] << 2, addr << 2
            else:
                check(mode == 3, "unrecognized PMP mode")
                mask = addr ^ (addr + 1)
                low, high = (addr & ~mask) << 2, ((addr | mask) + 1) << 2
            regions.append(Span(low, high, byte & 7, bool(byte & 128)))
        check(tuple(regions) == PROFILE, "PMP profile mismatch")
        return tuple(regions)


def capture(sdk):
    # The SDK's actual no-debug branch, default PMP state, scratch stack.
    run = Loader(sdk, b"")
    m = run.m
    requests = Requests(m)
    m.reg_write(rv.UC_RISCV_REG_SP, SP)
    m.reg_write(RA, RETURN)
    m.emu_start(REGION, RETURN, count=200, timeout=2000000)
    check(m.reg_read(PC) == RETURN and m.reg_read(rv.UC_RISCV_REG_SP) == SP, "region return")
    return requests


def allowed(regions, addr, size, need):
    # Require a complete range and explicit permission even on unlocked spans.
    return 0 < size and 0 <= addr < addr + size <= 1 << 32 and any(
        r.start <= addr and addr + size <= r.stop and r.permissions & need == need for r in regions)


class Checked(Joined):
    def __init__(self, sdk, raw, image, session, regions):
        self.regions = regions
        self.blocks = set()
        super().__init__(sdk, raw, image, session.finish(), session.input)
        for start, size, need in ((SRAM, self.end_rx - SRAM, EXEC), (STACK, BOX - STACK, READ | WRITE)):
            check(allowed(regions, start, size, need), f"outside requested span: {start:#x} {need}")
        self.accesses = [0, 0, 0]

    def require(self, addr, size, bit):
        check(allowed(self.regions, addr, size, bit), f"outside requested span: {addr:#x} {bit}")
        if bit in (READ, WRITE, EXEC):
            self.accesses[bit.bit_length() - 1] += 1

    def boundary(self, m, pc, size, name):
        super().boundary(m, pc, size, name)
        # Reject before the scalar load/store. Exceptions inside Unicorn's
        # typed C read callback have no integer result. Still check and
        # count each actual address and width in the bus callbacks below.
        if self.trial.primitive:
            operation, addr = self.trial.primitive
            need = READ if operation == "esp_mmio_read32" else WRITE
            check(allowed(self.regions, addr, 4, need), f"outside requested span: {addr:#x} {need}")

    def block(self, m, pc, size, arg):
        if self.started or pc == SRAM:
            self.require(pc, size, EXEC)
            self.blocks.add(pc)
        super().block(m, pc, size, arg)

    def ram(self, m, access, addr, size, value, arg):
        if self.started:
            self.require(addr, size, READ if access == uc.UC_MEM_READ else WRITE)
        super().ram(m, access, addr, size, value, arg)

    def read(self, m, offset, size, base):
        if self.started:
            self.require(base + offset, size, READ)
        return super().read(m, offset, size, base)

    def write(self, m, offset, size, value, base):
        if self.started:
            self.require(base + offset, size, WRITE)
        super().write(m, offset, size, value, base)


def verify(sdk, elf):
    requests = capture(sdk)
    regions = requests.result()
    image, raw, _ = built(elf, PROBE)
    session = Session().play()
    good = Checked(sdk, raw, image, session, regions)
    good.expect(0, [DARK, LIT, DARK], session.feeds)
    check(all(count > 0 for count in good.accesses), "unobserved access class")
    check({SRAM, image.sym["esp_app_main"], image.sym["park"]} <= good.blocks, "missing app blocks")
    print("PMA/PMP: 32 custom, 14 standard; supervised access checks R/W/X:", good.accesses)
    for r in regions:
        check(allowed(regions, r.start, r.stop - r.start, r.permissions), "full-span denial")
        for addr, size in ((r.start - 1, 2), (r.stop - 2, 4), (r.stop, 1), (r.start, 0)):
            check(not allowed(regions, addr, size, READ), "partial or zero-sized access")
        for kind in (READ, WRITE, EXEC):
            check(allowed(regions, r.stop - 1, 1, kind) == bool(r.permissions & kind), "end byte")
    # Alter a COPY of observed requests, never the SDK or its state.
    for bank, key, bit in (("pma", 0xBC0, 0), ("pma", 0xBD4, 4), ("pma", 0xBCF, 29),
                           ("bounds", 5, 2), ("words", 1, 8), ("words", 3, 31)):
        damaged = deepcopy(requests)
        getattr(damaged, bank)[key] ^= 1 << bit
        try:
            damaged.result()
        except Rejected:
            continue
        raise RuntimeError("damaged CPU policy accepted")
    # Only subtract access in the independent fixture. Require the first
    # relevant request to fail, not an unrelated loader or trace error.
    for index, bit, addr, need in ((2, EXEC, SRAM, EXEC), (2, WRITE, STACK, READ | WRITE),
                                   (0, READ, 0x20001000, READ), (5, READ, 0x60010134, READ),
                                   (5, WRITE, 0x6000A000, WRITE)):
        reduced = list(regions)
        reduced[index] = replace(regions[index], permissions=regions[index].permissions & ~bit)
        try:
            trial = Checked(sdk, raw, image, session, reduced)
            trial.expect(0, [DARK, LIT, DARK], session.feeds)
        except Rejected as err:
            check(str(err) == f"outside requested span: {addr:#x} {need}", f"wrong rejection: {err}")
            continue
        raise RuntimeError("missing permission not detected")
    print("24 boundary refusals, six rejected policy mutations, five denied permission cases")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk", type=Path)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    verify(args.sdk, args.elf)
