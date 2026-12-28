"""Independent artifact and startup checks. No adapter, device connection or packet input."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from subprocess import check_output
import sys

from elftools.elf.elffile import ELFFile

from frame_rv32 import BASE, RO, STACK, check, rv, uc

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tooling"))
import duet_ledger  # noqa: E402

SHA = "9fa76685eca16fe951a28201f7625b11e170c3c1e26d9cfd22be0cd021f66438"
LOW, TOP, END = 0x40811000, 0x40850000, 0x40852000
EVEN, ODD = TOP+2048, TOP+4096
PC, SP, A0 = rv.UC_RISCV_REG_PC, rv.UC_RISCV_REG_SP, rv.UC_RISCV_REG_A0


def relink(out):
    """Rerun tool commands, without invoking the builder or writing new outputs."""
    def match(output, *args):
        check(check_output([*args, "-o", "-"], cwd=out) == (out / output).read_bytes(), output)

    match("linked.bc", "llvm-link", "_start.ll", "ether.ll", "trap.ll", "moves.ll", "globals.ll",
          "target.ll", ROOT / "firmware/supervised/control.ll", ROOT / "runtime/ether/support.ll")
    match("machine.ll", "opt",
          "-internalize-public-api-list=_start,esp_app_main,trap,stack,esp_mmio_read32,esp_mmio_write32,memcpy,memset",
          "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify", "linked.bc", "-S")
    match("machine.o", "llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=+m,+a,+c,+zicsr,+zifencei",
          "-target-abi=ilp32", "-O2", "--riscv-min-jump-table-entries=65536", "-filetype=obj", "machine.ll")
    match("duet.elf", "ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
          "--fatal-warnings", "-T", "ram.ld", "machine.o")
    check(check_output(["llvm-nm", "-n", "-S", "duet.elf"], cwd=out).strip()
          == (out / "symbols.txt").read_bytes().strip(), "symbols")


class Image:
    def __init__(self, out):
        proof = ROOT / "docs/firstlight/duet.json"
        check((out / "provenance.json").read_bytes() == proof.read_bytes(), "changed manifest")
        doc = json.loads(proof.read_text())
        for base, field in ((out, "sha256"), (ROOT, "inputs")):
            for name, digest in doc[field].items():
                check(sha256((base / name).read_bytes()).hexdigest() == digest, "drift: " + name)
        check(duet_ledger.inspect(out) == doc["ledger"], "ledger mismatch")
        raw = (out / "duet.elf").read_bytes()
        check(sha256(raw).hexdigest() == SHA, "unknown duet")
        elf = ELFFile(BytesIO(raw))
        self.text, self.ro, zero = (s.data() for s in elf.iter_segments(type="PT_LOAD"))
        check(len(self.text) == 25108 and len(self.ro) == 14 and not zero, "span sizes")
        self.sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
        self.poll, = (v for k, v in self.sym.items() if ".NetStack.poll_" in k)
        check(self.sym["_start"] == BASE and self.sym["park"] == BASE+64
              and self.sym["__stack_top"] == TOP, "entry and stack")

    def cpu(self, fill):
        m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
        for addr, data, flags in ((BASE, self.text, uc.UC_PROT_READ | uc.UC_PROT_EXEC),
                                  (RO, self.ro, uc.UC_PROT_READ),
                                  (LOW, bytes([fill])*(END-LOW), uc.UC_PROT_READ | uc.UC_PROT_WRITE)):
            m.mem_map(addr, (len(data)+4095) & ~4095, flags)
            m.mem_write(addr, data)
        m.reg_write(SP, 0xffff0000)
        m.reg_write(rv.UC_RISCV_REG_MSTATUS, 8)
        m.reg_write(rv.UC_RISCV_REG_MIE, 0xffffffff)
        return m


def ready(m, image):
    check(m.reg_read(SP) == TOP and m.reg_read(rv.UC_RISCV_REG_MTVEC) == image.sym["trap"]
          and m.reg_read(rv.UC_RISCV_REG_MIE) == 0 and not m.reg_read(rv.UC_RISCV_REG_MSTATUS) & 8,
          "wrong CPU state")


def parked(m, image, result):
    check(not m.query(uc.UC_QUERY_TIMEOUT) and m.reg_read(PC) == image.sym["park"]
          and m.reg_read(A0) == result, "wrong park, timeout or result")
    ready(m, image)


def run(image, m, result=0):
    m.emu_start(BASE, image.sym["park"], count=25_000_000, timeout=12_000_000)
    parked(m, image, result)


def self_test(out):
    image = Image(out)
    relink(out)
    for fill in (0, 255, 0xa5, 0x5a):
        m = image.cpu(fill)
        run(image, m)
        check(m.mem_read(TOP, 4) == b"\x07\0\0\0" and not any(m.mem_read(EVEN, 4)+m.mem_read(ODD, 4)),
              "incomplete exchange")
        check(int.from_bytes(m.mem_read(TOP+4, 4), "little") == 7, "unexpected send attempts")
    print("Independent RV32 relink matched; four SRAM fills reached park with result 0 and both slots clear.")


if __name__ == "__main__":
    self_test(Path(sys.argv[1]))
