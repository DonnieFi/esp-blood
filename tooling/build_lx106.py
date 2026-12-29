"""Build and account for one pinned RAM-only LX106 experiment. No device I/O."""
import hashlib
import io
import json
import os
import re
import struct
import sys
from collections import Counter
from functools import reduce
from operator import xor
from pathlib import Path

from elftools.elf.elffile import ELFFile
from probe_lx106 import BLOOD, ESP, GNU, check_versions, require, run, target_headers

TOOLS = Path(__file__).resolve().parent
APP = TOOLS.parent / "firmware/lx106"
IRAM = 0x40100000
NAME = r"blood\$pulse_pulse\.main\$[0-9a-f]{32}"
IMAGE = "pulse.ram.bin"


def translate(out):
    run("blood", "build", "lxtarget.main", "--release", "-o", out / "lxtarget",
        cwd=TOOLS / "lx106target")
    run("blood", "build", "pulse.main", "--release", "--emit", "ir", "--target",
        "wasm32-unknown-unknown", "-o", out / "ir", cwd=APP)
    shard, = (p for p in Path("ir").iterdir() if re.fullmatch(r"\d+-shard_\d+\.ll", p.name))

    def select(stage, src, dest):
        text = run(out / "lxtarget", stage, source=src.read_text()) + "\n"
        Path(dest).write_text(text)
        return text

    front = select("front", shard, "target.ll")
    require([s for s in front.splitlines() if s.startswith("target ")] == target_headers(),
            "IR layout does not match Espressif Clang")
    run("opt", "-passes=verify,always-inline,default<Oz>,globaldce,verify",
        "-S", "target.ll", "-o", "small.ll")
    ir = Path("small.ll").read_text()
    root, = re.findall(r"^define .*", ir, re.MULTILINE)
    entry, = re.findall(r'@"(' + NAME + r')"\(\)', root)
    require(ir.count(" call ") == 4 and ir.count("call i32 @__lx106_ccount()") == 3
            and ir.count("call void @__lx106_rsil15()") == 1, "Unexpected calls")
    accesses = Counter(re.findall(r"\b(?:load|store) \S+ \S+", ir))
    require(accesses == {"load volatile i32,": 6, "store volatile i32": 11}, "Unexpected MMIO")
    llc = (ESP / "llc", "-march=xtensa", "-mcpu=esp8266", "-mattr=-windowed",
           "-O2", "-verify-machineinstrs")
    run(*llc, "-stop-after=finalize-isel", "small.ll", "-o", "raw.mir")
    select("machine", Path("raw.mir"), "selected.mir")
    run(*llc, "-start-after=finalize-isel", "-filetype=obj", "selected.mir", "-o", "pulse.o")
    return entry


def link(entry):
    trace = run(GNU + "ld", "--no-undefined", "--no-relax", "--fatal-warnings", "--trace",
                "--orphan-handling=error", "-T", APP / "ram.ld", "-e", entry,
                "-Map=pulse.raw.map", "-o", "pulse.elf", "pulse.o")
    # Keep the original and a whitespace-clean version for git.
    lines = Path("pulse.raw.map").read_text().splitlines()
    Path("pulse.map").write_text("\n".join(line.rstrip() for line in lines).rstrip() + "\n")
    require(trace == "pulse.o" and not run(GNU + "nm", "-u", "pulse.elf"), "Unexpected link")
    symbols = run(GNU + "nm", "-S", "-n", "pulse.elf")
    Path("symbols.txt").write_text(symbols + "\n")

    def sections(file, kind, names):
        elf = ELFFile(io.BytesIO(Path(file).read_bytes()))
        require(elf.elfclass == 32 and elf.little_endian and elf["e_machine"] == "EM_XTENSA"
                and elf["e_type"] == kind, file + ": not a 32-bit little-endian Xtensa " + kind)
        allocated = [s for s in elf.iter_sections() if s["sh_flags"] & 2]
        require(sorted(s.name for s in allocated) == names and
                all(s["sh_type"] == "SHT_PROGBITS" and s["sh_flags"] == 6 for s in allocated),
                file + ": unexpected allocation")
        return elf

    obj = sections("pulse.o", "ET_REL", [".literal", ".text"])
    elf = sections("pulse.elf", "ET_EXEC", [".text"])
    literals = obj.get_section_by_name(".literal").data()
    start = IRAM + len(literals)
    size = obj.get_section_by_name(".text")["sh_size"]
    end = start + size
    require(symbols.splitlines() == [f"{start:08x} {size:08x} T {entry}", f"{start:08x} T code_begin",
                                    f"{end:08x} T code_end"], "Not a single Blood function")
    require(not any(s["sh_type"] in ("SHT_REL", "SHT_RELA") for s in elf.iter_sections()),
            "Unresolved relocation")
    text = elf.get_section_by_name(".text")
    raw = text.data()
    seg, = (s for s in elf.iter_segments() if s["p_type"] == "PT_LOAD")
    require(seg["p_paddr"] == seg["p_vaddr"] == text["sh_addr"] == IRAM
            and seg["p_memsz"] == seg["p_filesz"] == len(raw) <= 32768 and seg.data() == raw
            and seg["p_flags"] == 5 and elf["e_entry"] == start, "Unexpected segment")
    require(raw.startswith(literals) and start % 4 == 0 and len(raw) >= end - IRAM
            and raw[end - IRAM:] == bytes(-end % 4), "Pool or alignment changed")
    return start, end, raw


def decode(start, end, raw):
    bounds = ("-d", f"--start-address={start:#x}", f"--stop-address={end:#x}", "pulse.elf")
    dis = run(GNU + "objdump", *bounds)
    Path("disassembly.txt").write_text(dis + "\n")
    other = run(ESP / "llvm-objdump", "--mcpu=esp8266", *bounds)
    rows = re.findall(r"^([0-9a-f]+):\s+([0-9a-f]+)\s+(\S+)([^\n]*)", dis, re.MULTILINE)
    vendor = re.findall(r"^([0-9a-f]+):[^\t]*\t(\S+)([^\n]*)", other, re.MULTILINE)
    allowed = {"add.n", "and", "beqz", "bgeu", "bltu", "bne", "bnez", "j", "l32i.n", "l32r", "memw",
               "mov.n", "movi", "movi.n", "or", "rsil", "rsr.ccount", "s32i.n", "slli", "srli",
               "sub", "xor"}
    pc, prev = start, None
    used, targets, pcs = set(), set(), set()
    counts = Counter()
    for (addr, word, op, args), (vaddr, vop, vargs) in zip(rows, vendor, strict=True):
        if vop == "rsr" and vargs.endswith(", ccount"):
            vop = "rsr.ccount"
        require(vaddr == addr and op == vop and op in allowed and int(addr, 16) == pc,
                "Unexpected decode at " + addr)
        encoded = bytes.fromhex(word)[::-1]
        require(len(encoded) in (2, 3) and raw[pc - IRAM:].startswith(encoded)
                and not re.search(r"\ba1\b", args), "Instruction bytes or stack use at " + addr)
        require((op in ("l32i.n", "s32i.n")) == (prev == "memw"), "MMIO barrier mismatch")
        if op == "l32r" or op == "j" or op.startswith("b"):
            dest = int(args.split("<")[0].split(",")[-1], 16)
            (used if op == "l32r" else targets).add(dest)
        if pc == start:
            require(op == "rsil" and args.endswith(", 15"), "Missing initial interrupt mask")
        counts[op] += len(encoded)
        pcs.add(pc)
        pc += len(encoded)
        prev = op
    require(pc == end and targets <= pcs and used == set(range(IRAM, start, 4)),
            "Incomplete decode, branch outside code or wrong pool")
    require(counts["rsil"] == 3 and counts["rsr.ccount"] == 9 and counts["memw"] == 51,
            "Unexpected special instructions")
    return {"instructions": len(rows), "opcode_bytes": dict(counts)}


def check_image(image, start, raw):
    headers = struct.pack("<4sIII", b"\xe9\x01\x00\x20", start, IRAM, len(raw))
    padding = bytes((-1 - len(raw)) % 16)
    checksum = bytes([reduce(xor, raw, 0xef)])
    require(image == headers + raw + padding + checksum, "Wrong E9 image, payload or checksum")
    return {"headers": len(headers), "padding": len(padding), "checksum": len(checksum)}


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    os.chdir(out)
    check_versions()
    require(run("esptool", "version").splitlines()[-1] == "5.7.0", "Need esptool 5.7.0")
    entry = translate(out)
    start, end, raw = link(entry)
    code = decode(start, end, raw)
    run("esptool", "--chip", "esp8266", "elf2image", "--version", "1", "--output", "ram-", "pulse.elf")
    image, = Path(".").glob("ram-*.bin")
    image.rename(IMAGE)
    frame = check_image(Path(IMAGE).read_bytes(), start, raw)
    files = {}
    for name in ("target.ll", "small.ll", "raw.mir", "selected.mir", "pulse.o", "pulse.elf",
                 "pulse.raw.map", "pulse.map", "symbols.txt", "disassembly.txt", IMAGE):
        data = Path(name).read_bytes()
        files[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    ledger = {"compiler": BLOOD, "entry": entry, "first_pc": hex(start), "end_exclusive": hex(end), **code,
              "iram": {"literals": start - IRAM, "code": end - start,
                       "alignment": IRAM + len(raw) - end, "total": len(raw)},
              "application_dram": 0, "application_stack": 0, "flash_written": 0,
              "e9_overhead": frame, "files": files}
    Path("ledger.json").write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n")
    print(entry, hex(start), "IRAM", len(raw), "bytes")
    print(IMAGE, files[IMAGE])


if __name__ == "__main__":
    require(len(sys.argv) == 2, "usage: python3 tooling/build_lx106.py NEW_OUTPUT_DIRECTORY")
    build(Path(sys.argv[1]).resolve())
