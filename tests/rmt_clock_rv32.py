"""Read-only C6 RMT encoding check, separate from the pinned First Light binary."""
import argparse
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory

from claim_boot import RESET, Claim
from elftools.elf.elffile import ELFFile
from firstlight_rv32 import CLK, CONF, PCR, RMT, SOURCE, Image, check, rv, uc
from stagecopy_rv32 import CODE, DONE, PAYLOAD, ROOT, STACK
from timed_rv32 import OK, PRESS, RELEASE

ORDER = (CLK, SOURCE, CONF)
MASKS = (3, 0x7FFFFF, 0xFF00)
LEGACY = (1, 0x500000, 0x800)
CURRENT = (1, 0x500040, 0x800)


def build(upstream, out):
    spec = importlib.util.spec_from_file_location("probe", ROOT / "tooling/build-standalone.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    b.MACHINE = ROOT / "runtime/rmtclock"
    b.compile_root(b.base["load_retarget"](upstream), out, "rmtclock.main", "observe", ".text", 2)
    b.run("llvm-link", "observe.ll", b.TARGET, "-o", "probe.bc", cwd=out)
    b.run("opt", "-internalize-public-api-list=observe",
          "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
          "probe.bc", "-S", "-o", "final.ll", cwd=out)
    ir = (out / "final.ll").read_text()
    check(" asm " not in ir and ir.count(" volatile ") == 1 and "load volatile i32" in ir,
          "unexpected target helper")
    b.run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=" + b.FEATURES,
          "-target-abi=ilp32", "-O2", "-filetype=obj", "final.ll", "-o", "probe.o", cwd=out)
    trace = b.run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined", "--trace",
                  "--fatal-warnings", f"-Ttext={CODE:#x}", "-e", "observe", "probe.o",
                  "-o", "probe.elf", cwd=out)
    check(trace == "probe.o" and not b.run("llvm-nm", "-u", "probe.elf", cwd=out), "wrong link")
    with (out / "probe.elf").open("rb") as f:
        elf = ELFFile(f)
        text = elf.get_section_by_name(".text")
        funcs = {s.name: s["st_size"] for s in elf.get_section_by_name(".symtab").iter_symbols()
                 if s["st_info"]["type"] == "STT_FUNC"}
        check(elf["e_entry"] == text["sh_addr"] == CODE and len(text.data()) <= 4096,
              "unexpected probe layout")
        check(set(funcs) == {"observe", "esp_mmio_read32"} and sum(funcs.values()) == text["sh_size"],
              "unattributed code")
        return text.data(), funcs


def observe(code, values, status, count):
    m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
    for base in (CODE, DONE):
        m.mem_map(base, 4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
    m.mem_map(STACK - 4096, 4096, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
    m.mem_write(CODE, code)
    m.reg_write(rv.UC_RISCV_REG_SP, STACK)
    m.reg_write(rv.UC_RISCV_REG_RA, DONE)
    reads = []

    def read(cpu, offset, size, base):
        i = len(reads)
        check(i < count and size == 4 and base + offset == ORDER[i % 3], "unexpected read")
        reads.append(base + offset)
        return values[i]

    def write(*args):
        raise RuntimeError("probe wrote to MMIO")

    for base in (PCR, RMT):
        m.mmio_map(base, 4096, read, base, write, base)
    m.emu_start(CODE, DONE, count=500)
    check(m.reg_read(rv.UC_RISCV_REG_PC) == DONE and m.reg_read(rv.UC_RISCV_REG_SP) == STACK,
          "probe did not return cleanly")
    check(len(reads) == count and m.reg_read(rv.UC_RISCV_REG_A0) == status, "incorrect observation")


class Capture(Claim):
    def start(self):
        super().start()  # retain every assertion of the original receiver
        self.tx_settings.append((self.regs[CLK], self.regs[SOURCE], self.config))


def verify(upstream, app):
    image = Image(app)
    check(image.sha == PAYLOAD, "unexpected application")
    with TemporaryDirectory(dir=ROOT / ".local") as tmp:
        code, sizes = build(upstream, Path(tmp))
    trial = Capture(image, RESET, (OK, OK, OK), PRESS + RELEASE)
    trial.tx_settings = []
    trial.run()
    check(len(trial.tx_settings) == 3, "missing transmit")
    for snapshot in trial.tx_settings:
        check(tuple(v & mask for v, mask in zip(snapshot, MASKS)) == LEGACY, "unexpected encoding")
        observe(code, snapshot * 2, 1, 6)

    refused = accepted = 0
    for status, state in enumerate((LEGACY, CURRENT), 1):
        observe(code, state * 2, status, 6)
        for index in range(6):
            for bit in range(32):
                change = 1 << bit
                values = list(state * 2)
                values[index] ^= change
                if MASKS[index % 3] & change:
                    # Flipping B[0] selects the other recognized encoding.
                    # Only the second sample can reveal that disagreement.
                    switched = index % 3 == 1 and change == 0x40
                    observe(code, values, 0, 6 if switched else index + 1)
                    refused += 1
                else:
                    observe(code, values, status, 6)
                    accepted += 1
    print(f"RV32: {sizes}, three legacy TX snapshots, both encodings, "
          f"{refused} refusals, {accepted} unrelated changes; rate not measured")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("claim_elf", type=Path)
    args = parser.parse_args()
    verify(args.blood_esp.resolve(), args.claim_elf)
