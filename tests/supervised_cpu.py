"""Check a read-only Blood CPU probe and interrupt refusal in real RV32 instructions."""
import argparse
from pathlib import Path

from firstlight_rv32 import Image, SRAM, check, rv, uc
from startup import verify as startup

PLIC, MATRIX = 0x20001000, 0x60010000
STATUS = (PLIC, PLIC + 12, MATRIX + 0x134, MATRIX + 0x138, MATRIX + 0x13C)
QUIET = [("r", a, 0) for a in STATUS]
PC, SP = rv.UC_RISCV_REG_PC, rv.UC_RISCV_REG_SP


def core(image):
    """No assumed CPU stack, interrupt mask, RAM contents or trap vector."""
    m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
    for addr, size, prot, data in image.loads:
        m.mem_map(addr, (size + 4095) & ~4095, prot)
        m.mem_write(addr, data or b"\xa5" * size)
    m.reg_write(SP, startup.BAD_SP)
    m.reg_write(rv.UC_RISCV_REG_MSTATUS, startup.MIE)
    m.reg_write(rv.UC_RISCV_REG_MIE, 0x888)
    m.reg_write(rv.UC_RISCV_REG_MTVEC, 0x1001)
    return m


class Trace:
    """Observe the compiled program; a transcript can stop only at a real boundary."""
    def __init__(self, image, expected):
        self.image, self.expected = image, expected
        self.m = core(image)
        self.index = 0
        self.primitive = self.result = None
        self.entered = False
        self.pages = set()
        self.attach({addr & ~4095 for _, addr, _ in expected})
        for key in ("esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
            addr = image.sym[key]
            self.m.hook_add(uc.UC_HOOK_CODE, self.boundary, key, addr, addr)

    def attach(self, pages):
        for base in sorted(pages - self.pages):
            self.m.mmio_map(base, 4096, self.read, base, self.write, base)
            self.pages.add(base)

    def boundary(self, m, pc, size, key):
        check(self.primitive is None, "unused primitive")
        if key == "esp_app_main":
            check(not self.entered and m.reg_read(SP) == self.image.stack_top, "bad entry")
            self.entered = True
        elif key == "park":
            check(self.entered and m.reg_read(SP) == self.image.stack_top, "bad return")
            self.result = m.reg_read(rv.UC_RISCV_REG_A0)
            m.emu_stop()
        else:
            check(self.entered, "access before entry")
            self.primitive = key, m.reg_read(rv.UC_RISCV_REG_A0)

    def access(self, kind, addr, size, data=None):
        op = "esp_mmio_read32" if kind == "r" else "esp_mmio_write32"
        check(self.primitive == (op, addr) and size == 4 and addr % 4 == 0, "unexpected MMIO")
        self.primitive = None
        check(self.index < len(self.expected), f"extra access {kind} {addr:#x}")
        io, expected, word = self.expected[self.index]
        check((kind, addr) == (io, expected) and (kind == "r" or data == word),
              f"access {self.index}: {(kind, hex(addr), data)} vs {(io, hex(expected), word)}")
        self.index += 1
        return word

    def read(self, m, offset, size, base):
        return self.access("r", base + offset, size)

    def write(self, m, offset, size, value, base):
        self.access("w", base + offset, size, value)

    def run(self, result):
        self.m.emu_start(self.image.entry, 0, count=1_000_000, timeout=2_000_000)
        check(self.result == result and self.index == len(self.expected),
              f"park {self.result} after {self.index}, expected {result} after {len(self.expected)}")


def early(image):
    # The shared prefix harness maps neither stack nor MMIO.
    startup.fault(startup.start(image), image, 2, 0xFFFFFFFF)
    for wrong in (image.sym["trap"] | 1, image.sym["trap"] + 256):
        m = startup.start(image)
        m.reg_write(rv.UC_RISCV_REG_MTVEC, wrong)
        m.emu_start(image.sym["abi_entry"], 0, count=40)
        check(m.reg_read(PC) == image.sym["park"] + 2 and m.reg_read(SP) == startup.BAD_SP,
              "unverified trap vector reached the stack")


def verify(elf):
    image = Image(elf)
    early(image)
    good = Trace(image, QUIET * 2)
    good.run(0)
    startup.fault(good.m, image, 5, PLIC)
    for reg, value in ((rv.UC_RISCV_REG_MSTATUS, 8), (rv.UC_RISCV_REG_MIE, 0x888),
                       (rv.UC_RISCV_REG_MTVEC, 0x1801), (rv.UC_RISCV_REG_MIP, 2)):
        bad = Trace(image, [])
        pc = image.sym["esp_app_main"]
        def change(m, *_):
            m.reg_write(reg, value)
            check(m.reg_read(reg) == value, "CSR change did not stick")

        bad.m.hook_add(uc.UC_HOOK_CODE, change, None, pc, pc)
        bad.run(8)

    # Unicorn 2.1.4 ignores host writes of MSIP/MTIP/MEIP to mip.
    # Model those external inputs at the output of the real csrr, never
    # alter the comparison, PC, loaded bytes, or expected refusal.
    text, = (b for _, _, _, b in image.loads if b)
    offset, = (i for i in range(0, len(text) - 3, 2)
               if int.from_bytes(text[i:i + 4], "little") & 0xFFFFF07F == 0x34402073)
    dest = rv.UC_RISCV_REG_X0 + ((int.from_bytes(text[offset:offset + 4], "little") >> 7) & 31)
    following = SRAM + offset + 4
    for signal in (8, 128, 2048):
        bad = Trace(image, [])
        bad.m.hook_add(uc.UC_HOOK_CODE, lambda m, *_: m.reg_write(dest, signal),
                       None, following, following)
        bad.run(8)
    count = 0
    for i, (_, addr, _) in enumerate(QUIET * 2):
        for bit in range(32):
            Trace(image, (QUIET * 2)[:i] + [("r", addr, 1 << bit)]).run(8 + i // len(QUIET))
            count += 1
    print(f"CPU: {count} interrupt negatives, 4 CSR changes, 2 bad vectors, "
          "3 modeled pending inputs, 2 injected stackless traps; no MMIO writes. RV32 only.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
