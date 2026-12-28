"""Call the compiled memory helpers directly; check proof inputs and negative controls."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from random import Random
import sys
from tempfile import TemporaryDirectory

from elftools.elf.elffile import ELFFile
from unicorn import riscv_const as rv
import unicorn as uc

from frame_rv32 import check, Image, STACK, TOP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tooling"))
from network_ledger import inspect  # noqa: E402

PIN = ROOT / "docs/firstlight/network.json"


def memory(image, length, seed):
    check(0 <= length <= 4096, "buffer size")
    rng = Random(seed)
    for name in ("memcpy", "memset"):
        m = image.cpu(0x5c)
        regs = [getattr(rv, "UC_RISCV_REG_S" + str(i)) for i in range(12)]
        saved = [rng.getrandbits(32) for _ in regs]
        for reg, value in zip(regs, saved):
            m.reg_write(reg, value)
        value = (seed | 0x80000000) & 0xffffffff
        dest, src = 0xf1234567, 0xf0123456  # unmapped for n=0
        arena = STACK + 8192
        initial = rng.randbytes(16384)
        expect = bytearray(initial)
        if length:
            src = arena + 32 + rng.randrange(0, 8)
            dest = arena + 8192 + 32 + rng.randrange(0, 8)
            data = initial[src-arena:src-arena+length] if name == "memcpy" else bytes([value & 255])*length
            expect[dest-arena:dest-arena+length] = data
        m.mem_write(arena, initial)
        m.reg_write(rv.UC_RISCV_REG_A0, dest)
        m.reg_write(rv.UC_RISCV_REG_A1, src if name == "memcpy" else value)
        m.reg_write(rv.UC_RISCV_REG_A2, length)
        m.reg_write(rv.UC_RISCV_REG_SP, TOP)
        m.reg_write(rv.UC_RISCV_REG_RA, image.sym["park"])
        touched = []

        def watch(m, access, addr, width, data, unused):
            if not TOP-128 <= addr < TOP:
                check(width == 1, "not a byte transfer")
                touched.append((access, addr))

        m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, watch)
        m.emu_start(image.sym[name], image.sym["park"], timeout=2_000_000, count=200000)
        check(m.reg_read(rv.UC_RISCV_REG_PC) == image.sym["park"] and
              m.reg_read(rv.UC_RISCV_REG_A0) == dest and m.reg_read(rv.UC_RISCV_REG_SP) == TOP and
              [m.reg_read(reg) for reg in regs] == saved, f"{name} ILP32")
        accesses = []
        for i in range(length):
            if name == "memcpy":
                accesses.append((uc.UC_MEM_READ, src+i))
            accesses.append((uc.UC_MEM_WRITE, dest+i))
        check(touched == accesses and m.mem_read(arena, len(expect)) == expect, f"{name} range/value")


def verify(out):
    proof = json.loads((out / "provenance.json").read_bytes())
    check(proof == json.loads(PIN.read_bytes()), "proof pin")
    for parent, field in [(ROOT, "inputs"), (out, "sha256")]:
        for name, expected in proof[field].items():
            check(sha256((parent / name).read_bytes()).hexdigest() == expected, name)
    for name, expected in proof["upstream"].items():
        check(sha256((out / "ws" / name.removeprefix("net/")).read_bytes()).hexdigest() == expected, name)
    check(proof["ledger"] == inspect(out), "ledger mismatch")


def mutations(out):
    names = ["net.elf", "machine.o", "net.map", "machine.ll", "disassembly.txt",
             "_start.ll", "ether.ll", "trap.ll", "moves.ll", "globals.ll"]
    inputs = {name: (out / name).read_bytes() for name in names}

    def flipped(name, section):
        data = bytearray(inputs[name])
        header = ELFFile(BytesIO(data)).get_section_by_name(section)
        data[header["sh_offset"]] ^= 1
        return data

    cases = [
        ("net.elf", flipped("net.elf", ".text"), "relocation mismatch"),
        ("machine.o", flipped("machine.o", ".flash.text"), "relocation mismatch"),
        ("net.elf", flipped("net.elf", ".rodata"), "constant layout"),
        ("net.map", inputs["net.map"].replace(b"machine.o:", b"extra.o:", 1), "unknown or repeated"),
        ("machine.ll", inputs["machine.ll"] + b"\ndeclare ptr @malloc(i32)\n", "unexpected external"),
        ("machine.ll", inputs["machine.ll"] + b"\n@flag = internal global i8 0\n", "writable global"),
        ("disassembly.txt", inputs["disassembly.txt"].replace(b"30047073", b"30047072", 1), "reset sequence"),
    ]
    with TemporaryDirectory(dir=out) as scratch:
        shadow = Path(scratch)
        for name, data in inputs.items():
            (shadow / name).write_bytes(data)
        inspect(shadow)
        for name, data, expected in cases:
            check(data != inputs[name], "ineffective mutation")
            (shadow / name).write_bytes(data)
            try:
                inspect(shadow)
            except ValueError as exc:
                check(expected in str(exc), f"wrong rejection: {exc}")
            else:
                raise AssertionError(f"accepted mutation: {name}")
            (shadow / name).write_bytes(inputs[name])
    print("PASS pinned proof and", len(cases), "independent mutation controls")


if __name__ == "__main__":
    path = Path(sys.argv[1])
    if len(sys.argv) == 4:
        memory(Image(path), int(sys.argv[2]), int(sys.argv[3]))
    else:
        verify(path.parent)
        mutations(path.parent)
        image = Image(path)
        for length, seed in [(0, 0), (1, 0x7ffffffe), (17, 0x5eadbe81), (257, 7), (1536, 321), (4096, 63)]:
            memory(image, length, seed)
        print("PASS zero, short, long, unaligned, return, preservation and guard cases")
