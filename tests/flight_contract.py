"""Retain independent negative controls on the offline Flight loader and ELF pair."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from struct import pack
import sys
from zlib import crc32

from elftools.elf.elffile import ELFFile

from duet_confirmed import Confirmed
from duet_contract import BASE as APP, ROOT, RO, TOP as STACK, check, relink
from firstlight_rv32 import Image
from flight_ledger import BASE, OUTPUTS, RECORD, attribute, inspect
from supervised_cpu import early

SHA = "f7bf4f72d5b96ea1ab78d2a8c28e11c4592eea3cd12f1aa377dfd20bca036dc7"
HEADER, SOURCE, TOP = BASE+4096, BASE+4144, BASE+65536
TEXT, SIZE, WORDS = 25108, 25124, 6281


class Inputs:
    def __init__(self, folder, application):
        self.app = Confirmed(application)
        self.stage = Image(folder / "relay.elf")
        check(self.stage.sha == SHA and self.stage.entry == BASE and self.stage.stack_top == TOP,
              "unknown loader")
        self.text = self.stage.loads[0][3]
        self.payload = self.app.text + self.app.ro + bytes(2)
        check(APP == 0x40800000 and RO == APP+0xc000 and STACK == APP+0x50000
              and len(self.text) == 782 and len(self.app.text) == TEXT and len(self.app.ro) == 14,
              "load extents")
        check(len(self.payload) == SIZE == 4*WORDS and crc32(self.payload) == 0x0b38dc38 and
              sha256(self.payload).hexdigest() == "7bf7b659f2a0c7dd594b0f690642e289db33c4a353bf66be85ec98c21ce7f032",
              "wrong payload")
        self.header = pack("<4s11I", b"DUL1", 48, APP, 2, APP, TEXT, RO, 14,
                           SIZE, crc32(self.payload), 0, 0)
        self.block = self.header + self.payload
        check(APP+TEXT == 0x40806214 < RO and RO+16 < 0x40810000 < 0x40852000 < BASE
              and BASE+len(self.text) < HEADER and HEADER+len(self.header) == SOURCE
              and SOURCE+TEXT == 0x40867244 and SOURCE+SIZE == 0x40867254 < TOP-16384
              and TOP == 0x40870000 < 0x4087c610, "overlapping memory")


def controls(folder):
    files = {k: (folder / k).read_bytes() for k in OUTPUTS}

    def flip(path, section, offset):
        data = bytearray(files[path])
        data[ELFFile(BytesIO(data)).get_section_by_name(section)["sh_offset"]+offset] ^= 1
        return bytes(data)

    def reject(file, mutation, expected):
        check(mutation != files[file], "empty mutation")
        try:
            attribute({**files, file: mutation})
        except ValueError as exc:
            check(str(exc) == expected, f"expected {expected}: {exc}")
        else:
            raise AssertionError("missed " + expected)

    linked, obj, dis = "relay.elf", "machine.o", "disassembly.txt"
    reject(linked, flip(linked, ".text", 0x2c6), "unexpected gap")
    reject(obj, flip(obj, ".flash.text", 0), "relocation mismatch")
    reject(linked, flip(linked, ".text", 0x142), "relocation mismatch")
    reject("relay.map", files["relay.map"].replace(b"machine.o:", b"extra.o:", 1), "unexpected link input")
    reject("esp_app_main.ll", files["esp_app_main.ll"] + b"\n; asm extra\n", "untracked helper")
    reject("machine.ll", files["machine.ll"] + b"\ndefine void @extra() { ret void }\n", "untracked helper")
    reject(dis, files[dis].replace(b"30047073", b"30047077", 1), "instruction or ABI drift")
    # Deliberately inconsistent decode labels: isolate the graph checks
    # from the independent assembler and disassembler replay.
    reject(dis, files[dis].replace(b"0x4086014a", b"0x4086013e", 1), "branch after fence")
    reject(dis, files[dis].replace(b"0x4086014a", b"0x40860148", 1), "changed refusal")
    reject(dis, files[dis].replace(b"\tbeqz\t", b"\tbnez\t", 1), "missing guard")
    # Mutate both copies consistently so relocation replay cannot be the reason.
    changed = files.copy()
    for path, name, offset in ((linked, ".text", 0x13a), (obj, ".flash.text", 0x106)):
        data = bytearray(files[path])
        at = ELFFile(BytesIO(data)).get_section_by_name(name)["sh_offset"]+offset
        check(data[at:at+4] == bytes.fromhex("0f100000"), "missing original fence")
        data[at:at+4] = bytes.fromhex("13000000")
        changed[path] = bytes(data)
    try:
        attribute(changed)
    except ValueError as exc:
        check(str(exc) == "critical instruction changed", "wrong missing-fence refusal")
    else:
        raise AssertionError("accepted no-op for fence.i")
    print("Eleven rejected object, map, IR, padding, call, decoder, graph and fence controls.")


def verify(folder, application):
    check(json.loads(RECORD.read_bytes()) == inspect(folder), "Flight ledger drift")
    relink(application)
    inputs = Inputs(folder, application)
    early(inputs.stage)
    controls(folder)
    print("Matched both LLVM replays, fixed entry, 12-word header, disjoint ranges and target bytes.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
