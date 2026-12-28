"""Run a saved v5.5.7 C6 bootloader ELF's verified-load entry. Offline only."""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from struct import pack, unpack_from

from elftools.elf.elffile import ELFFile
from app_frame import LIMIT, SLOT, built
from firstlight_rv32 import END, SRAM, check, rv, uc
from loader_reference import pinned, verify as loader_check

SDK_ELF = "1b2b70c527d5fc99369830a2acff30ec5c1ca696f7fab98e5b522d75ac921b7f"
SDK_BIN = "6720af6312e64cbccd35fbfff3c37ee774d3d3bc358dfc9be467e3cef95fdbd0"
SHA_CTX = 0x40875634  # SDK bss, 216 bytes, immediately before bootloader_image_hdr
SAVED = [getattr(rv, f"UC_RISCV_REG_S{i}") for i in range(12)]
META, PART, RETURN, SP = 0x40840000, 0x40840200, 0x40850000, 0x4087C600
PAGE, XIP = 65536, 0x42000000
INDEX, CONTENT, CONFIG = 0x60002380, 0x6000237C, 0x60002384
PC, RA, A0 = rv.UC_RISCV_REG_PC, rv.UC_RISCV_REG_RA, rv.UC_RISCV_REG_A0
XOR_TEST, DIGEST_TEST = 0x40870B44, 0x40870C94


def load_sdk(m, elf, packed):
    """Copy exactly the three packed segments, comparing them to the ELF."""
    check(unpack_from("<I", packed, 4)[0] == elf["e_entry"], "SDK entry mismatch")
    loads = list(elf.iter_segments(type="PT_LOAD"))
    check(packed[1] == len(loads) == 3, "SDK segment count")
    pos = 24
    for _ in range(packed[1]):
        addr, size = unpack_from("<II", packed, pos)
        pos += 8
        load, = (p for p in loads if p["p_vaddr"] <= addr < p["p_vaddr"] + p["p_filesz"])
        loads.remove(load)
        expected = load.data()[addr - load["p_vaddr"]:]
        payload = packed[pos:pos + size]
        check(payload == expected + bytes(-len(expected) % 4), "packed SDK bytes differ")
        m.mem_write(addr, payload)
        pos += size
    bss = elf.get_section_by_name(".dram0.bss")
    m.mem_write(bss["sh_addr"], bytes(bss["sh_size"]))


class Loader:
    """Model only the ROM services and hardware used by this pinned ELF."""

    def __init__(self, sdk, raw):
        code = pinned(sdk / "bootloader/bootloader.elf", SDK_ELF)
        elf = ELFFile(BytesIO(code))
        self.entry = elf.get_section_by_name(".symtab").get_symbol_by_name(
            "bootloader_load_image")[0]["st_value"]
        self.raw = raw
        self.events, self.maps, self.pages = [], [], {}
        self.counter = self.ticks = self.index = 0
        self.cache = True
        self.hash = self.final = self.comparison = None
        self.sha_enabled = False
        m = self.m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
        m.mem_map(SRAM, END - SRAM)
        m.mem_write(SRAM, b"\xa5" * (END - SRAM))
        load_sdk(m, elf, pinned(sdk / "bootloader/bootloader.bin", SDK_BIN))
        m.mem_write(PART, pack("<II", SLOT, LIMIT - SLOT))
        m.mem_map(0x40000000, 4096, uc.UC_PROT_EXEC | uc.UC_PROT_READ)
        # Return stubs only on the synthetic ROM page, never in the SDK image.
        m.mem_write(0x40000000, pack("<I", 0x00008067) * 1024)
        m.hook_add(uc.UC_HOOK_CODE, self.rom, None, 0x40000000, 0x40000FFF)
        for pc in (0x4086EF3E, 0x4086F5A4, 0x4086F5B0, XOR_TEST, DIGEST_TEST,
                   0x40870226, 0x40870246):
            m.hook_add(uc.UC_HOOK_CODE, self.observe, None, pc, pc)
        for base in (0x60002000, 0x600B0000, 0x600B2000, 0x600C2000):
            m.mmio_map(base, 4096, self.read, base, self.write, base)
        for index in (0, 1, 255):
            base = XIP + index * PAGE
            m.mmio_map(base, PAGE, self.flash, base, self.write, base)

    def translate(self, addr, size):
        page, offset = divmod(addr - XIP, PAGE)
        check(self.cache and page in self.pages and offset + size <= PAGE, "unmapped flash")
        start = self.pages[page] * PAGE + offset - SLOT
        check(0 <= start <= len(self.raw) - size, "outside supplied flash")
        return self.raw[start:start + size]

    def flash(self, m, offset, size, base):
        return int.from_bytes(self.translate(base + offset, size), "little")

    def read(self, m, offset, size, base):
        addr = base + offset
        check(size == 4 and not addr % 4, "register width")
        # Synthetic revision 0 development part, debugger absent, 64 KiB pages.
        if addr in (CONFIG, 0x600B0834, 0x600B0840, 0x600B0850, 0x600C2074,
                    0x600B0C10, 0x600B0C18):
            return 0
        if addr == 0x600B0C14:
            return self.ticks
        if addr == 0x600B2808:
            return 0x91234567 ^ self.counter
        raise RuntimeError(f"unexpected MMIO read {addr:#x}")

    def write(self, m, offset, size, value, base):
        addr = base + offset
        check(size == 4 and not addr % 4, "register width")
        if addr == INDEX and value < 256:
            self.index = value
        elif addr == CONTENT and value == 0:
            self.pages.pop(self.index, None)
        elif addr == CONTENT and 0x200 <= value < 0x240:
            self.pages[self.index] = value & 0x1FF
            self.maps.append((self.index, self.pages[self.index]))
        elif addr == 0x600B0C10 and value == 1 << 28:
            self.ticks += 1
        else:
            raise RuntimeError(f"unexpected MMIO write {addr:#x}={value:#x}")

    def observe(self, m, pc, size, _):
        if pc in (XOR_TEST, DIGEST_TEST):
            if pc == XOR_TEST:
                self.events.append(("xor", m.reg_read(A0 + 4) == m.reg_read(A0 + 3)))
            else:
                check(self.final is not None and self.comparison == (self.raw[-32:], self.final),
                      "not a full comparison of appended and computed digest")
                self.events.append(("digest", m.reg_read(A0) == 0))
            return
        # Only the three ESP-specific cycle CSR reads; leave comparisons intact.
        word = int.from_bytes(m.mem_read(pc, 4), "little")
        check(size == 4 and word & 0xFFFFF07F == 0x7E202073, f"abort or unknown CSR {pc:#x}")
        self.counter += 4096
        m.reg_write(rv.UC_RISCV_REG_X0 + ((word >> 7) & 31), self.counter)
        m.reg_write(PC, pc + size)

    def data(self, addr, length):
        if XIP <= addr < XIP + 256 * PAGE:
            # A ROM hash update can straddle the 64 KiB boundary.
            parts = []
            while length:
                take = min(length, PAGE - (addr % PAGE))
                parts.append(self.translate(addr, take))
                addr += take
                length -= take
            return b"".join(parts)
        check(SRAM <= addr <= END - length, "ROM argument outside RAM")
        return self.m.mem_read(addr, length)

    def rom(self, m, pc, size, _):
        check(m.reg_read(rv.UC_RISCV_REG_SP) % 16 == 0, "misaligned ROM call")
        op = pc - 0x40000000
        a, b, c, d = (m.reg_read(A0 + i) for i in range(4))
        result = 0
        if op == 0x018:  # POWERON_RESET
            result = 1
        elif op == 0x044:
            result = 80  # ticks per microsecond for logging, not timing evidence
        elif op == 0x028:  # printf output and return count are not modeled
            pass
        elif op == 0x774:
            check(not self.sha_enabled, "duplicate SHA enable")
            self.sha_enabled = True
        elif op == 0x4A8:
            check(SRAM <= a <= END - c, "memset range")
            m.mem_write(a, bytes([b & 255]) * c)
            result = a
        elif op == 0x4AC:
            check(SRAM <= a <= END - c, "memcpy destination")
            m.mem_write(a, bytes(self.data(b, c)))
            result = a
        elif op == 0x4B4:
            left, right = self.data(a, c), self.data(b, c)
            if m.reg_read(RA) == DIGEST_TEST:
                check(c == 32 and self.comparison is None, "digest memcmp width or count")
                self.comparison = (bytes(left), bytes(right))
            result = (left > right) - (left < right)
        elif op == 0x690:
            # bootloader_munmap returns disabled; the next map disables again.
            self.cache = False
        elif op == 0x694:
            check(not self.cache, "double cache enable")
            self.cache = True
        elif op == 0x780:
            check(self.sha_enabled and a == SHA_CTX and b == 2 and self.hash is None,
                  "expected one SHA-256 context in SDK bss")
            self.hash = sha256()
        elif op == 0x78C:
            check(self.hash is not None and self.final is None and a == SHA_CTX and not d,
                  "SHA update")
            self.hash.update(self.data(b, c))
        elif op == 0x790:
            check(self.hash is not None and a == SHA_CTX and SRAM <= b <= END - 32,
                  "SHA finish")
            check(self.final is None, "multiple SHA finishes")
            self.final = self.hash.digest()
            m.mem_write(b, self.final)
        else:
            raise RuntimeError(f"unmodeled ROM call {pc:#x}")
        m.reg_write(A0, result & 0xFFFFFFFF)

    def run(self):
        m = self.m
        for i, reg in enumerate(SAVED):
            m.reg_write(reg, 0xBAD00000 + i)
        m.reg_write(rv.UC_RISCV_REG_SP, SP)
        m.reg_write(RA, RETURN)
        m.reg_write(A0, PART)
        m.reg_write(A0 + 1, META)
        m.emu_start(self.entry, RETURN, count=2_000_000, timeout=4_000_000)
        check(m.reg_read(PC) == RETURN and m.reg_read(rv.UC_RISCV_REG_SP) == SP,
              "SDK did not return normally")
        check(all(m.reg_read(reg) == 0xBAD00000 + i for i, reg in enumerate(SAVED)),
              "SDK changed callee-saved register")
        return m.reg_read(A0)


def returned(loader, text):
    raw = loader.raw
    # Compare every byte of the SDK metadata, not just a success return.
    offsets = (32, 0x128, 0x128 + len(text) + (-len(text) % 4) + 8, 0x10020)
    headers = b"".join(raw[off - 8:off] for off in offsets)
    addresses = pack("<4I", *(SLOT + off for off in offsets))
    expected = (pack("<I", SLOT) + raw[:24] + headers.ljust(128, b"\0")
                + addresses.ljust(64, b"\0") + pack("<I", len(raw))
                + raw[-32:] + pack("<II", 0, PAGE))
    check(loader.m.mem_read(META, 0x108) == expected, "metadata mismatch")
    check(loader.final == sha256(raw[:-32]).digest() == raw[-32:], "ROM SHA stream")
    check({(0, 1), (1, 2), (255, 1), (255, 2)} <= set(loader.maps), "missing SDK maps")
    loaded = text + bytes(-len(text) % 4)
    check(loader.m.mem_read(SRAM, PAGE) == loaded.ljust(PAGE, b"\xa5"),
          "SRAM load, padding, gap or stack mismatch")


def verify(sdk, elf):
    loader_check(sdk, elf)
    _, raw, text = built(elf)
    ok = [("xor", True), ("digest", True)]
    loader = Loader(sdk, raw)
    check(loader.run() == 0 and loader.events == ok, "SDK verification incomplete")
    returned(loader, text)
    # Exercise the SDK directly: do not route damaged fixtures through the Python parser.
    cases = [
        (0, 0x2002, []), (12, 0xFFFFFFFF, []), (32, 0xFFFFFFFF, []), (24, 0x2002, []),
        (0x128, 0x2002, [("xor", False)]), (0x10020, 0x2002, [("xor", False)]),
        (-33, 0x2002, [("xor", False)]),
    ]
    cases.extend((i, 0x2002, [("xor", True), ("digest", False)]) for i in (-32, -16, -1))
    for index, status, events in cases:
        changed = bytearray(raw)
        changed[index] ^= 1
        bad = Loader(sdk, bytes(changed))
        check(bad.run() == status and bad.events == events, f"wrong SDK verdict at {index}")
        check(bad.m.mem_read(META, 0x108) == bytes(0x108), "failed load retained metadata")
        if index in (-32, -16, -1):
            check(bad.final == loader.final, "unexpected change to hashed input")
    print(f"SDK verified-load: XOR + digest, metadata, first 64 KiB SRAM; "
          f"{len(cases)} SDK rejections. Simulated services, no boot.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sdk_build", type=Path)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    verify(args.sdk_build, args.elf)
