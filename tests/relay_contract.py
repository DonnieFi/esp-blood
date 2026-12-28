"""Independent checks on the compiled relay. No boot envelope or device."""
from io import BytesIO
import json
from pathlib import Path
import sys

from elftools.elf.elffile import ELFFile

from firstlight_rv32 import Image, check
from supervised_cpu import early

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tooling"))
from relay_ledger import BASE, MANIFEST, OUTPUTS, attribute, inspect  # noqa: E402

SHA = "e10d05ef266de8f777dc4478166b89aaa58bdd5edde6ff7434e650454698d084"


def relay(elf):
    image = Image(elf)
    check(image.sha == SHA and image.entry == BASE and image.stack_top == BASE+65536,
          "unreviewed relay or stack")
    return image


def verify(folder):
    observed = inspect(folder)
    check(json.loads(MANIFEST.read_bytes()) == observed, "relay ledger drift")
    image = relay(folder / "relay.elf")
    early(image)
    files = {name: (folder / name).read_bytes() for name in OUTPUTS}

    def flip(file, section, delta):
        data = bytearray(files[file])
        data[ELFFile(BytesIO(data)).get_section_by_name(section)["sh_offset"]+delta] ^= 1
        return bytes(data)

    def reject(changes, message):
        try:
            attribute({**files, **changes})
        except ValueError as exc:
            check(str(exc) == message, f"wanted {message}, got {exc}")
        else:
            raise AssertionError("missed " + message)

    linked, obj = "relay.elf", "machine.o"
    reject({linked: flip(linked, ".text", 0x254)}, "vector fill")
    reject({obj: flip(obj, ".flash.text", 0)}, "relocation replay")
    reject({linked: flip(linked, ".text", 0x144)}, "relocation replay")
    reject({"relay.map": files["relay.map"].replace(b"machine.o:", b"extra.o:", 1)},
           "link contributions")
    reject({"esp_app_main.ll": files["esp_app_main.ll"] + b"\n; asm extra\n"},
           "unexpected root assembly")
    reject({"machine.ll": files["machine.ll"] + b"\ndefine void @extra() { ret void }\n"},
           "untraced helper")
    reject({"disassembly.txt": files["disassembly.txt"].replace(b"30047073", b"30047077", 1)},
           "bad instruction encoding")
    # Test the control-flow observer itself with two inconsistent decoder
    # labels. The full replay also checks objdump against the ELF.
    for before, after, reason in (
            (b"0x4082014c", b"0x40820140", "branch into handoff"),
            (b"0x408200d4", b"0x4082013c", "missing transfer guard")):
        reject({"disassembly.txt": files["disassembly.txt"].replace(before, after, 1)}, reason)
    # Even consistent object/ELF tampering must trip the fixed reset, transfer
    # or trap contract independently of provenance and compiler replay.
    for offset, section, delta in ((0, ".text.start", 0), (32, ".text.start", 32),
                                    (0x13c, ".flash.text", 0x108), (0x300, ".iram1.text", 0)):
        reject({linked: flip(linked, ".text", offset), obj: flip(obj, section, delta)},
               "critical instruction drift")
    print("Pinned relay, trap and two bad-vector controls; 13 independent ledger refusals.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
