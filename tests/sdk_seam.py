"""SDK verified-load on a synthetic C6 slot. No boot, device or image output."""
import argparse
import resource
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from

from firstlight_rv32 import check, rv
from sdk_load import (
    A0,
    LIMIT,
    META,
    PAGE,
    PART,
    PC,
    RA,
    RETURN,
    SAVED,
    SLOT,
    SP,
    XIP,
    Loader,
    returned,
)
from sector_seam import (
    BLANK,
    BLOCK,
    FRAME_BYTES,
    NATIVE_BYTES,
    SIZE,
    SPAN,
    STOP,
    checked_retry,
    fixtures,
)

NATIVE_META = "db7a91efd54cfeb09abc26fa51549b179096643e76a75392ec6216f946b18085"
OK = [("xor", True), ("digest", True)]
BAD_SUM = [("xor", False)]
BAD_DIGEST = [("xor", True), ("digest", False)]


class Reads(Loader):
    """Preserve Loader's cache and translation checks; watch every byte it requested."""

    def __init__(self, sdk, full, length):
        check(len(full) == SIZE and length in (FRAME_BYTES, NATIVE_BYTES), "unexpected input")
        self.slot = full[SLOT:LIMIT]
        # Used only for observer bounds and digest expectations. Guest receives
        # the entire partition extent in its arguments, never this length.
        super().__init__(sdk, self.slot[:length])
        self.cover = bytearray(len(self.slot))
        self.trace = sha256()
        if length == NATIVE_BYTES:
            # The larger image needs virtual pages 2..9 too. No initial MMU
            # entries: reads must still use a guest-installed mapping.
            for index in range(2, 10):
                base = XIP + index * PAGE
                self.m.mmio_map(base, PAGE, self.flash, base, self.write, base)

    def translate(self, addr, size):
        data = super().translate(addr, size)
        index, offset = divmod(addr-XIP, PAGE)
        pos = self.pages[index] * PAGE + offset - SLOT
        check(size > 0 and data == self.slot[pos:pos+size], "unexpected mapped input")
        self.trace.update(pack("<III", addr, pos, size))
        self.trace.update(data)
        self.cover[pos:pos+size] = b"\x01" * size
        return data

    def native(self):
        # Same ABI as Loader.run. The 790368-byte baseline needs a separate
        # instruction budget; never resume or credit an incomplete run.
        m = self.m
        for i, reg in enumerate(SAVED):
            m.reg_write(reg, 0xBAD00000 + i)
        m.reg_write(rv.UC_RISCV_REG_SP, SP)
        m.reg_write(RA, RETURN)
        m.mem_write(PART, pack("<II", SLOT, LIMIT - SLOT))
        m.reg_write(A0, PART)
        m.reg_write(A0 + 1, META)
        m.emu_start(self.entry, RETURN, count=6000000, timeout=8000000)
        check(m.reg_read(PC) == RETURN and m.reg_read(rv.UC_RISCV_REG_SP) == SP
              and all(m.reg_read(reg) == 0xBAD00000+i for i, reg in enumerate(SAVED)),
              "incomplete native10 verification or ABI violation")
        return m.reg_read(A0)


def verdict(sdk, full, text, events):
    size = FRAME_BYTES if text is not None else NATIVE_BYTES
    cpu = Reads(sdk, full, size)
    status = cpu.run() if text is not None else cpu.native()
    check(status == (0 if events == OK else 0x2002) and cpu.events == events, "wrong SDK verdict")
    consumed = 24 if not events else size - 32 if events == BAD_SUM else size
    check(all(cpu.cover[:consumed]) and not any(cpu.cover[consumed:]), "read coverage")
    meta = bytes(cpu.m.mem_read(META, 264))
    if events != OK:
        check(meta == bytes(264), "failed load kept metadata")
        return
    check(unpack_from("<I", meta, 220)[0] == size and cpu.final == cpu.raw[-32:]
          and cpu.final == sha256(cpu.raw[:-32]).digest(), "unexpected image extent or digest")
    if text is not None:
        returned(cpu, text)
    else:
        check(sha256(meta).hexdigest() == NATIVE_META and len(cpu.maps) == 27
              and {p for _, p in cpu.maps} == set(range(1, 14)), "native10 metadata or maps")
    return cpu.trace.digest(), meta, cpu.maps


def verify(sdk, elf, native):
    saved, trial, text = fixtures(sdk, elf, native)
    stock = verdict(sdk, saved, None, OK)
    expected = verdict(sdk, trial, text, OK)
    # Erase the last sector, then put back the frame and a variable tail.
    # The entire valid frame is identical in all these failed media states.
    for n in (112, 113, 255, 256, 4095):
        pos = STOP - BLOCK + n
        damaged = trial[:pos] + BLANK[n:] + trial[STOP:]
        check(damaged != trial and saved[SLOT+FRAME_BYTES:STOP] != damaged[SLOT+FRAME_BYTES:STOP],
              "missing tail fault")
        check(verdict(sdk, damaged, text, OK) == expected, "tail affected SDK trace")
        restored = checked_retry(saved, damaged)
        check(verdict(sdk, restored, None, OK) == stock, "restored native10 verification differs")

    for pos in (SLOT+FRAME_BYTES, STOP-1):
        # Flip exactly the same physical byte in both layouts.
        for template, code, events in ((trial, text, OK), (saved, None, BAD_SUM)):
            flipped = bytearray(template)
            flipped[pos] ^= 1
            result = verdict(sdk, bytes(flipped), code, events)
            if code is not None:
                check(result == expected, "neighbor got consumed by the witness")
            checked_retry(saved, flipped)
    for start, end, events in ((SLOT, SLOT+BLOCK, []), (SLOT+BLOCK-1, SLOT+BLOCK, BAD_SUM),
                               (SLOT+FRAME_BYTES-1, SLOT+FRAME_BYTES, BAD_DIGEST)):
        damaged = trial[:start] + b"\xff" * (end-start) + trial[end:]
        verdict(sdk, damaged, text, events)
        checked_retry(saved, damaged)
    check(STOP-SLOT == SPAN and FRAME_BYTES % BLOCK == 112, "unexpected seam")
    print("SDK: 5 incomplete tails and 2 one-byte faults indistinguishable from intact witness;")
    print("5 retries verified as native10, 2 native10 checksum and 3 witness faults refused.")
    print("Simulated load only, no application execution or physical recovery. Hardware NO-GO.")


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sdk", "witness_elf", "native10_app"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    verify(args.sdk, args.witness_elf, args.native10_app)
