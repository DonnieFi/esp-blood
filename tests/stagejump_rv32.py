"""One uninterrupted RV32 run from the Blood launcher to the First Light button."""
import argparse
import importlib.util
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from claim_boot import RESET, Claim
from elftools.elf.elffile import ELFFile
from firstlight_rv32 import GPIO, MUX, PCR, RMT, Image, Rejected, check, rv, uc
from stagecopy_rv32 import (
    CODE,
    DESCRIPTOR,
    DEST,
    DONE,
    LIMIT,
    PAYLOAD,
    ROOT,
    SOURCE,
    STACK,
)
from stagecopy_rv32 import build as build_copy
from timed_rv32 import OK, PRESS, RELEASE, TIMER


def build(upstream, out):
    original, sizes = build_copy(upstream, out)
    spec = importlib.util.spec_from_file_location("jump", ROOT / "tooling/build-standalone.py")
    b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b)
    b.MACHINE = ROOT / "runtime/stagejump"
    b.compile_root(b.base["load_retarget"](upstream), out, "stagejump.main", "launch", ".text", 2)
    b.run("llvm-link", "launch.ll", b.MACHINE / "sync.ll", "-o", "launch.bc", cwd=out)
    b.run("opt", "-internalize-public-api-list=launch",
          "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify",
          "launch.bc", "-S", "-o", "final.ll", cwd=out)
    b.run("llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=" + b.FEATURES,
          "-target-abi=ilp32", "-O2", "-filetype=obj", "final.ll", "-o", "launch.o", cwd=out)
    trace = b.run("ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                  "--fatal-warnings", "--trace", f"-Ttext={CODE:#x}", "-e", "launch",
                  f"--defsym=firstlight_start={DEST:#x}", "copy.o", "launch.o",
                  "-o", "transfer.elf", cwd=out)
    check(trace.splitlines() == ["copy.o", "launch.o"]
          and not b.run("llvm-nm", "-u", "transfer.elf", cwd=out), "unexpected link")
    with (out / "transfer.elf").open("rb") as f:
        elf = ELFFile(f)
        text = elf.get_section_by_name(".text")
        code = text.data()
        start = elf["e_entry"]
        table = elf.get_section_by_name(".symtab")
        syms = {s.name: s["st_value"] for s in table.iter_symbols()}
        funcs = {s.name: s["st_size"] for s in table.iter_symbols()
                 if s["st_info"]["type"] == "STT_FUNC"}
        check(text["sh_addr"] == CODE and code.startswith(original) and len(code) <= 4096,
              "copy implementation or layout changed")
        check(start == syms["launch"] == CODE + len(original) and syms["firstlight_start"] == DEST,
              "unexpected entry")
        check(set(funcs) == {*sizes, "launch"} and sum(funcs.values()) == len(code),
              "unaccounted helper")
    asm = b.run("llvm-objdump", "-d", "transfer.elf", cwd=out)
    fence, = re.findall(r"(?m)^([0-9a-f]+):\s+0000100f\s+fence\.i\s*$", asm)
    return code, start, int(fence, 16)


def transfer(program, image, *, fields=None, corrupt=None, fault=None, result=0):
    code, start, fence = program
    data, = (d for _, _, _, d in image.loads if d)
    check(image.sha == PAYLOAD and image.entry == DEST and len(data) == 2318,
          "unexpected application")
    payload = data + bytes(2)
    descriptor = [SOURCE, DEST, len(data), DEST, len(data)]
    for index, value in (fields or {}).items():
        descriptor[index] = value

    m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
    rw, rx = uc.UC_PROT_READ | uc.UC_PROT_WRITE, uc.UC_PROT_READ | uc.UC_PROT_EXEC
    for base, length, perm in (
        (CODE, 4096, rx), (STACK - 4096, 4096, rw), (DONE, 4096, rx),
        (DESCRIPTOR, 4096, uc.UC_PROT_READ), (SOURCE, 4096, uc.UC_PROT_READ),
        (DEST, LIMIT, rw), (DEST + LIMIT, 16384, rw),
    ):
        m.mem_map(base, length, perm)
    m.mem_write(CODE, code)
    m.mem_write(DESCRIPTOR, b"".join(x.to_bytes(4, "little") for x in descriptor))
    m.mem_write(SOURCE, payload)
    m.mem_write(DEST, b"\xa5" * len(payload))
    m.reg_write(rv.UC_RISCV_REG_SP, STACK)
    m.reg_write(rv.UC_RISCV_REG_RA, DONE)
    # Test-only negative controls. Never edit the source ELF or run a changed app.
    if fault == "source":
        m.mem_write(SOURCE, bytes([payload[0] ^ 1]))
    elif fault == "fence":
        m.mem_write(fence, bytes.fromhex("13000000"))  # NOP instead of fence.i
    elif fault == "target":
        m.mem_write(fence + 11, bytes([code[fence + 11 - CODE] ^ 0x40]))

    written = readback = 0
    path = []
    trial = Claim(image, RESET, (OK, OK, OK), PRESS + RELEASE)

    def memory(cpu, access, addr, n, value, _):
        nonlocal written, readback
        check(not path and n == 4 and addr + n <= DEST + len(payload),
              "access outside copy window")
        if access == uc.UC_MEM_WRITE:
            check(addr == DEST + written and not readback, "invalid copy order")
            written += n
        else:
            check(written == len(payload) and addr == DEST + readback, "incomplete copy")
            if readback == 0 and corrupt is not None:
                cpu.mem_write(DEST + corrupt, bytes([payload[corrupt] ^ 1]))
            readback += n

    def instruction(cpu, pc, n, _):
        # The host never sets PC. Observe the fence, AUIPC, JALR and first fetch
        # contiguously. Only grant execute after fence.i has retired.
        if not path:
            if pc != fence:
                check(CODE <= pc < CODE + len(code), "unexpected early fetch")
                return
            check(n == 4 and cpu.mem_read(pc, n) == bytes.fromhex("0f100000"), "missing fence")
            check(written == readback == len(payload), "premature transfer")
        elif len(path) == 1:
            check(pc == fence + 4 and n == 4 and
                  int.from_bytes(cpu.mem_read(pc, n), "little") & 0xfff == 0x097, "expected AUIPC")
            if fault == "late":
                cpu.mem_write(DEST, bytes([payload[0] ^ 1]))
            check(cpu.mem_read(DEST, len(payload)) == payload, "untrusted destination")
            cpu.mem_protect(DEST, 4096, rx)
        elif len(path) == 2:
            check(pc == fence + 8 and n == 4, "expected JALR")
            jalr = int.from_bytes(cpu.mem_read(pc, n), "little", signed=True)
            check(jalr & 0xfffff == 0x80e7 and
                  cpu.reg_read(rv.UC_RISCV_REG_RA) + (jalr >> 20) == DEST, "wrong jump target")
        elif len(path) == 3:
            check(pc == DEST and cpu.reg_read(rv.UC_RISCV_REG_RA) == fence + 12,
                  "not a CPU transfer to the application")
            check(STACK - 4096 <= cpu.reg_read(rv.UC_RISCV_REG_SP) <= STACK, "invalid caller stack")
        else:
            check(DEST < pc < DEST + len(data), "returned or escaped application")
            return
        path.append(pc)

    m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, memory,
               begin=DEST, end=DEST + LIMIT - 1)
    m.hook_add(uc.UC_HOOK_CODE, instruction)
    for addr in (GPIO, MUX, PCR, RMT, TIMER):
        m.mmio_map(addr, 4096, trial.read, addr, trial.write, addr)
    for name in ("esp_app_main", "park", "esp_mmio_read32", "esp_mmio_write32"):
        pc = image.sym[name]
        m.hook_add(uc.UC_HOOK_CODE, trial.boundary, name, begin=pc, end=pc)
    m.emu_start(start, DONE, timeout=3_000_000, count=1_000_000)
    if result:
        check(m.reg_read(rv.UC_RISCV_REG_PC) == DONE and m.reg_read(rv.UC_RISCV_REG_SP) == STACK
              and m.reg_read(rv.UC_RISCV_REG_A0) == result, "wrong failure return")
        check(not path and not trial.entered and not trial.reads, "failed load reached app")
        if result == 1:
            check(not written and not readback, "write on invalid descriptor")
        else:
            check(readback == (corrupt // 4 + 1) * 4, "missed corrupt word")
    else:
        check(len(path) == 4 and trial.stop == "next sample" and trial.index == len(trial.steps)
              and trial.claims == 1 and not trial.active and len(trial.frames) == 3
              and trial.polls == [2, 2, 2], "incomplete button sequence")
    return path


def verify(upstream, app):
    image = Image(app)
    with TemporaryDirectory(dir=ROOT / ".local") as tmp:
        program = build(upstream, Path(tmp))
    path = transfer(program, image)
    bad = [{0: DEST}, {1: SOURCE}, {3: DEST + 2}, {4: 2316}]
    for size in (0, 2, 2316, 2320, 0xFFFFFFFE):
        bad.append({2: size, 4: size})
    for fields in bad:
        transfer(program, image, fields=fields, result=1)
    for offset in (0, 1159, 2317, 2319):
        transfer(program, image, corrupt=offset, result=2)
    controls = {"source": "untrusted destination", "late": "untrusted destination",
                "fence": "missing fence", "target": "wrong jump target"}
    for fault, reason in controls.items():
        try:
            transfer(program, image, fault=fault)
        except Rejected as exc:
            check(str(exc) == reason, f"unexpected {fault} rejection: {exc}")
        else:
            raise RuntimeError(f"{fault} mutation escaped")
    print(f"{len(program[0])} code bytes; fence/transfer {[hex(pc) for pc in path]}; "
          f"3 frames, {len(bad)} layout refusals, 4 readback faults, 4 harness stops; simulation only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("claim_elf", type=Path)
    args = parser.parse_args()
    verify(args.blood_esp.resolve(), args.claim_elf)
