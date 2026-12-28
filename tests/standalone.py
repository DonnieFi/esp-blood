"""Independent simulator checks for the First Light machine build."""
import argparse
import hashlib
import json
from pathlib import Path

import debounce_rv32
import layout
import timed_rv32
from elftools.elf.elffile import ELFFile
from firstlight_rv32 import RAW, Image, Rejected, check, rv
from startup import verify as startup

ROOT = Path(__file__).resolve().parents[1]


def account(elf):
    """Account for every RX byte, including linker alignment before mtvec."""
    with elf.open("rb") as stream:
        obj = ELFFile(stream)
        text = obj.get_section_by_name(".text")
        symbols = obj.get_section_by_name(".symtab")
        funcs = sorted((s["st_value"], s["st_size"], s.name) for s in symbols.iter_symbols()
                       if s["st_info"]["type"] == "STT_FUNC")
        cursor = text["sh_addr"]
        padding = 0
        fixed = {"_start": 30, "trap": 14, "esp_mmio_read32": 4, "esp_mmio_write32": 4}
        for addr, size, name in funcs:
            if name == "trap":
                padding = (-cursor) % 256
                offset = cursor - text["sh_addr"]
                check(not any(text.data()[offset:offset + padding]), "nonzero alignment fill")
                cursor += padding
            check(addr == cursor and size > 0, "unexplained code gap or overlap")
            if name in fixed:
                check(size == fixed.pop(name), f"wrong {name} size")
            else:
                check(name == "esp_app_main" or name.startswith("blood$firstlight_firstlight."),
                      f"unexpected function {name}")
            cursor += size
        check(not fixed and cursor == text["sh_addr"] + text["sh_size"], "unaccounted code")
        return text["sh_size"], padding


def negative(image, pc, source, attempt, reason):
    # Mutate only a RAM copy in the emulator. Require the intended rejection.
    loads = []
    for addr, size, prot, data in image.loads:
        if addr <= pc < addr + len(data):
            at, other = pc - addr, source - addr
            data = data[:at] + data[other:other + 4] + data[at + 4:]
        loads.append((addr, size, prot, data))
    image.loads = loads
    try:
        attempt(image)
    except Rejected as exc:
        check(str(exc) == reason, f"unexpected rejection: {exc}")
        return
    raise RuntimeError(f"negative escaped: {reason}")


class Park(timed_rv32.Timed):
    def boundary(self, m, pc, size, name):
        if name == "park":
            check(m.reg_read(rv.UC_RISCV_REG_MTVEC) == self.image.sym["trap"]
                  and not m.reg_read(rv.UC_RISCV_REG_MIE)
                  and not m.reg_read(rv.UC_RISCV_REG_MSTATUS) & startup.MIE,
                  "machine state changed before park")
        super().boundary(m, pc, size, name)


def late(image):
    Park(image, (timed_rv32.TIMEOUT, timed_rv32.OK)).run(1)


def early(image):
    startup.fault(startup.start(image), image, 2, 0xFFFFFFFF)


def verify(elf, reference):
    expected = json.loads((ROOT / "docs/firstlight/provenance.json").read_text())
    check(hashlib.sha256(reference.read_bytes()).hexdigest() == expected["sha256"]["firstlight.elf"],
          "not the timed reference")
    layout.verify(elf)
    size, padding = account(elf)
    image = Image(elf)
    early(image)
    cpu = startup.start(image)
    startup.during_tx(cpu, image)
    startup.fault(cpu, image, 5, RAW)
    negative(Image(elf), image.entry, image.entry + 4, startup.start,
             "first instruction did not mask interrupts")
    trap = image.sym["trap"]
    negative(Image(elf), trap, trap + 4, early, "fault record lost or corrupted")
    late(image)
    # Replace the return-value mask with the existing mtvec write. The LEDs
    # and return code alone cannot detect a corrupt vector on the way out.
    code, = (data for _, _, _, data in image.loads if data)
    at = code.index(bytes.fromhex("1375f50f"))  # andi a0, a0, 255
    negative(Image(elf), image.entry + at, image.entry + 16, late,
             "machine state changed before park")
    debounce_rv32.verify(elf)
    cases = timed_rv32.verify(elf)["cases"]
    check(cases == timed_rv32.verify(reference)["cases"], "reference trace mismatch")
    print(f"{image.sha}: {size} RX bytes ({padding} alignment), {len(cases)} matching traces, "
          "debounce, dirty stack, two injected traps and three negative controls; simulation only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    parser.add_argument("reference", type=Path)
    args = parser.parse_args()
    verify(args.elf, args.reference)
