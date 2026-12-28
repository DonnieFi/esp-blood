"""Run a bounded Blood copy helper, not a flash bootloader, on simulated RV32."""
import argparse
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory

from claim_boot import RESET, Claim
from elftools.elf.elffile import ELFFile
from firstlight_rv32 import GPIO, MUX, PCR, RMT, Image, check, rv, uc
from timed_rv32 import OK, PRESS, RELEASE, TIMER

ROOT = Path(__file__).resolve().parents[1]
DEST, LIMIT = 0x40800000, 0xC000
CODE, STACK, DONE = 0x40820000, 0x40830000, 0x40831000
DESCRIPTOR, SOURCE = 0x40840000, 0x40841000
PAYLOAD = "317fd0e6b4506b97d6d31c2ac80cefaa24b593dfbefedfe9d49233a853e6cab6"


def build(upstream, out):
    spec = importlib.util.spec_from_file_location("stage", ROOT / "tooling/build-standalone.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    b.MACHINE = ROOT / "runtime/stagecopy"
    check(b.run("blood", "--version").startswith("blood 0.0.25 "), "wrong Blood")
    rt = b.base["load_retarget"](upstream)
    b.compile_root(rt, out, "stagecopy.main", "stage_copy", ".text", 2)
    # Reuse the two volatile word operations. Drop all reset, trap and stack
    # machinery. The simulator supplies a C6 caller, not a boot ROM.
    b.run("llvm-link", "stage_copy.ll", b.TARGET, "-o", "copy.bc", cwd=out)
    b.run("opt", "-internalize-public-api-list=stage_copy,esp_mmio_read32,esp_mmio_write32",
          "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
          "copy.bc", "-S", "-o", "copy.ll", cwd=out)
    ir = (out / "copy.ll").read_text()
    check(" asm " not in ir and ir.count(" volatile ") == 2, "unexpected target helpers")
    b.run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=" + b.FEATURES,
          "-target-abi=ilp32", "-O2", "-filetype=obj", "copy.ll", "-o", "copy.o", cwd=out)
    trace = b.run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                  "--fatal-warnings", "--trace", f"-Ttext={CODE:#x}", "-e", "stage_copy",
                  "copy.o", "-o", "copy.elf", cwd=out)
    check(trace == "copy.o" and not b.run("llvm-nm", "-u", "copy.elf", cwd=out), "unexpected link")
    with (out / "copy.elf").open("rb") as f:
        elf = ELFFile(f)
        text = elf.get_section_by_name(".text")
        funcs = {s.name: s["st_size"] for s in elf.get_section_by_name(".symtab").iter_symbols()
                 if s["st_info"]["type"] == "STT_FUNC"}
        check(elf["e_entry"] == text["sh_addr"] == CODE and text["sh_size"] <= 4096,
              "unexpected copy layout")
        check(set(funcs) == {"stage_copy", "esp_mmio_read32", "esp_mmio_write32"}
              and sum(funcs.values()) == text["sh_size"], "unattributed code")
        return text.data(), funcs


def trial(code, payload, expected, *, field=None, oversized=None, corrupt=None, bad_pad=False):
    size = len(payload)
    rounded = (size + 3) & ~3
    source = payload.ljust(rounded, b"\xff" if bad_pad else b"\0")
    words = [SOURCE, DEST, size, DEST, size]
    if field:
        words[field[0]] = field[1]
    if oversized is not None:
        words[2] = words[4] = oversized  # Exercise the bound, not a length mismatch.
    m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
    rw, rx = uc.UC_PROT_READ | uc.UC_PROT_WRITE, uc.UC_PROT_READ | uc.UC_PROT_EXEC
    m.mem_map(CODE, 4096, rx)
    m.mem_write(CODE, code)
    m.mem_map(DONE, 4096, rx)  # Unicorn fetches the caller page before honoring until.
    m.mem_map(STACK - 4096, 4096, rw)
    m.mem_map(DESCRIPTOR, 4096, uc.UC_PROT_READ)
    m.mem_write(DESCRIPTOR, b"".join(x.to_bytes(4, "little") for x in words))
    m.mem_map(SOURCE, LIMIT, uc.UC_PROT_READ)
    m.mem_write(SOURCE, source)
    m.mem_map(DEST, LIMIT, rw)
    m.mem_write(DEST, b"\xa5" * LIMIT)
    m.reg_write(rv.UC_RISCV_REG_SP, STACK)
    m.reg_write(rv.UC_RISCV_REG_RA, DONE)
    written = compared = 0

    def observe(cpu, access, addr, n, value, _):
        nonlocal written, compared
        if DEST <= addr < DEST + LIMIT:
            check(n == 4 and addr + n <= DEST + rounded, "copy out of bounds")
            if access == uc.UC_MEM_WRITE:
                check(addr == DEST + written and not compared, "unexpected write order")
                written += n
            else:
                check(written == rounded and addr == DEST + compared, "incomplete copy before readback")
                if not compared and corrupt is not None:
                    cpu.mem_write(DEST + corrupt, bytes([source[corrupt] ^ 1]))
                compared += n
        elif not STACK - 4096 <= addr < STACK:
            check(access == uc.UC_MEM_READ and n == 4 and
                  (DESCRIPTOR <= addr < DESCRIPTOR + 20 or SOURCE <= addr < SOURCE + rounded),
                  "undeclared data access")

    hook = m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, observe)
    m.emu_start(CODE, DONE, timeout=3_000_000, count=1_000_000)
    m.hook_del(hook)
    check(m.reg_read(rv.UC_RISCV_REG_PC) == DONE and m.reg_read(rv.UC_RISCV_REG_SP) == STACK,
          "copy failed to return cleanly")
    check(m.reg_read(rv.UC_RISCV_REG_A0) == expected, f"expected copy status {expected}")
    if expected == 1:
        check(written == compared == 0, "wrote despite invalid geometry")
    elif expected == 2:
        check(compared == (corrupt // 4 + 1) * 4, "missed first unequal word")
    else:
        check(written == compared == rounded and m.mem_read(DEST, rounded) == source,
              "payload differs after copy")
    return m


def handoff(m, image):
    # Only the harness changes permissions and PC. Do not reload the app.
    check(image.entry == DEST, "wrong entry")
    m.mem_protect(DEST, 4096, uc.UC_PROT_READ | uc.UC_PROT_EXEC)
    m.mem_map(DEST + LIMIT, 16384, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
    m.reg_write(rv.UC_RISCV_REG_SP, 0xDEAD0000)
    t = Claim(image, RESET, (OK, OK, OK), PRESS + RELEASE)
    for addr in (GPIO, MUX, PCR, RMT, TIMER):
        m.mmio_map(addr, 4096, t.read, addr, t.write, addr)
    for name in ("esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
        pc = image.sym[name]
        m.hook_add(uc.UC_HOOK_CODE, t.boundary, name, begin=pc, end=pc)
    m.emu_start(DEST, 0, timeout=2_000_000, count=1_000_000)
    check(t.stop == "next sample" and t.index == len(t.steps) and t.claims == 1
          and not t.active and len(t.frames) == 3 and t.polls == [2, 2, 2], "incomplete handoff")


def verify(upstream, app):
    image = Image(app)
    check(image.sha == PAYLOAD, "not the reviewed takeover ELF")
    data, = (d for _, _, _, d in image.loads if d)
    with TemporaryDirectory(dir=ROOT / ".local") as tmp:
        code, funcs = build(upstream, Path(tmp))
    handoff(trial(code, data, 0), image)
    # Synthetic length boundaries are copies only, never executed.
    for n in (2, 4, LIMIT - 2, LIMIT):
        trial(code, b"\x5a" * n, 0)
    wrong = [(0, SOURCE + 4), (0, DEST), (1, DEST + 2), (1, SOURCE),
             (1, DEST + LIMIT), (3, DEST + 4), (3, CODE), (4, len(data) - 2)]
    for field in wrong:
        trial(code, data, 1, field=field)
    for n in (0, 1, 3):
        trial(code, b"\0" * n, 1)
    for n in (LIMIT + 2, 0xFFFFFFFE):
        trial(code, data, 1, oversized=n)
    trial(code, data, 1, bad_pad=True)
    for at in (0, len(data) // 2, len(data) - 1, len(data) + 1):
        trial(code, data, 2, corrupt=at)
    print(f"RV32: {funcs}, {len(data)} payload bytes copied and three frames received; "
          "four size boundaries, 14 invalid layouts, four readback faults; no device boot")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("claim_elf", type=Path)
    args = parser.parse_args()
    verify(args.blood_esp.resolve(), args.claim_elf)
