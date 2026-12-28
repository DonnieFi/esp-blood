"""Strict independent check of an unsigned offline C6 fixture, not a general parser."""
import argparse
import runpy
from hashlib import sha256
from pathlib import Path
from struct import pack_into, unpack_from

from elftools.elf.elffile import ELFFile
from firstlight_rv32 import Image, Rejected, check
from standalone import account, early
from timer_boot import OK, PRESS, RELEASE, RESET, Clocked, sequence

ROOT = Path(__file__).resolve().parents[1]
TIMER_ELF = "b1ba5c8a6cf5ef519cfb245da2e703905dc27990f8d54344565aa662e6d34026"
SLOT = 0x10000
LIMIT = 0x187000


def inspect(raw, elf_sha, text):
    """Return only the validated executable load. No esptool code in this parser."""
    check(0 < len(raw) <= LIMIT - SLOT and len(raw) % 16 == 0, "slot or alignment")
    check(len(raw) >= 64, "truncated")
    check(raw[:4] == bytes.fromhex("e9040220"), "C6 layout profile")
    entry, = unpack_from("<I", raw, 4)
    check(entry == 0x40800000, "entry")
    check(raw[8:24] == bytes.fromhex("ee0000000d0000000063000000000001"), "C6 chip or revision")
    offset, xor, segments, mapped = 24, 0xEF, [], []
    for _ in range(raw[1]):
        check(offset + 8 <= len(raw) - 33, "segment header")
        address, size = unpack_from("<II", raw, offset)
        offset += 8
        check(size and not size % 4 and size <= len(raw) - 33 - offset, "segment size")
        if 0x42000000 <= address < 0x43000000:
            check((SLOT + offset) % 65536 == address % 65536, "page offset")
            mapped.append((address >> 16, (SLOT + offset) >> 16))
        payload = raw[offset:offset + size]
        for byte in payload:
            xor ^= byte
        segments.append((address, offset, payload))
        offset += size

    check(mapped == [(0x4200, 1), (0x4201, 2)], "two shared mappings")
    desc, code, pad, tag = segments
    check(desc[:2] == (0x42000020, 32) and len(desc[2]) == 256, "descriptor extent")
    d = desc[2]
    check(d[:16] == bytes.fromhex("3254cdab") + bytes(12), "descriptor magic or policy")
    check(d[16:48] == b"offline".ljust(32, b"\0") and d[48:80] == b"firstlight".ljust(32, b"\0")
          and d[80:112] == bytes(32) and d[112:144] == b"blood-0.0.25".ljust(32, b"\0"),
          "descriptor identity")
    check(d[144:176].hex() == elf_sha, "ELF digest")
    check(d[176:] == bytes.fromhex("0000630010") + bytes(75), "block revisions or MMU")
    check(code[:2] == (entry, 0x128) and 0 < len(code[2]) <= 0xC000, "SRAM window")
    check(code[2] == text + bytes(-len(text) % 4), "SRAM payload")
    check(pad[0] == 0 and not any(pad[2]), "alignment data")
    check(tag[:2] == (0x42010020, 0x10020) and tag[2] == sha256(text).digest(), "RX identity")
    end = offset | 15
    check(end + 33 == len(raw) and not any(raw[offset:end]), "image tail")
    check(raw[end] == xor, "XOR checksum")
    check(raw[end + 1:] == sha256(raw[:end + 1]).digest(), "image digest")
    return entry, code[2]


def elf_controls(elf):
    """Reject well-formed ELF headers with incompatible load contracts."""
    frame = runpy.run_path(str(ROOT / "tooling/firstlight_image.py"))["frame"]
    with elf.open("rb") as source:
        e = ELFFile(source)
        ph, step = e["e_phoff"], e["e_phentsize"]
    cases = (
        (24, 0x40800002), (ph + 12, 0x40800004), (ph + 16, 0xB0D),
        (ph + 20, 0xC001), (ph + 24, 7), (ph + step, 0),
        (ph + step + 8, 0x4080B000), (ph + step + 16, 4),
        (ph + step + 20, 0x3000), (ph + step + 24, 7),
    )
    for offset, value in cases:
        data = bytearray(elf.read_bytes())
        pack_into("<I", data, offset, value)
        try:
            frame(bytes(data))
        except ValueError as exc:
            check(str(exc) in ("not a First Light SRAM ELF", "unexpected SRAM contract"),
                  f"wrong rejection: {exc}")
            continue
        raise RuntimeError(f"accepted incompatible ELF field at {offset}")
    return len(cases)


def controls(raw, identity, text):
    # Check exact diagnostics so a stale digest cannot conceal an unchecked field.
    cases = [
        (0, "C6 layout profile"), (1, "C6 layout profile"), (2, "C6 layout profile"),
        (3, "C6 layout profile"), (4, "entry"), (12, "C6 chip or revision"),
        (17, "C6 chip or revision"), (23, "C6 chip or revision"),
        (24, "page offset"), (28, "segment size"), (32, "descriptor magic or policy"),
        (36, "descriptor magic or policy"), (48, "descriptor identity"),
        (176, "ELF digest"), (208, "block revisions or MMU"), (212, "block revisions or MMU"),
        (288, "SRAM window"), (296, "SRAM payload"),
        (296 + len(text) - 1, "SRAM payload"), (0x10017, "alignment data"),
        (0x10018, "page offset"), (0x10020, "RX identity"),
        (-34, "image tail"), (-33, "XOR checksum"), (-1, "image digest"),
    ]
    cases.extend((296 + i, "SRAM payload")
                 for i in range(len(text), len(text) + (-len(text) % 4)))
    for index, reason in cases:
        changed = bytearray(raw)
        changed[index] ^= 1
        reject(changed, identity, text, reason)
    for offset, value, reason in (
        (28, 0xFFFFFFFC, "segment size"), (292, 0, "segment size"),
        (288, 0x4080C000, "SRAM window"), (0x10018, 0, "two shared mappings"),
        (0x10018, 0x42000020, "two shared mappings"),
        # A third, correctly aligned mapping instead of the SRAM segment.
        (288, 0x42020128, "two shared mappings"),
    ):
        changed = bytearray(raw)
        pack_into("<I", changed, offset, value)
        reject(changed, identity, text, reason)
    reject(raw[:-16], identity, text, "segment size")
    reject(raw + bytes(16), identity, text, "image tail")
    reject(raw + bytes(LIMIT - SLOT), identity, text, "slot or alignment")
    return len(cases) + 9


def reject(raw, identity, text, reason):
    try:
        inspect(raw, identity, text)
    except Rejected as error:
        check(str(error) == reason, f"expected {reason}, got {error}")
        return
    raise RuntimeError(f"accepted damaged {reason}")


def built(elf, digest=TIMER_ELF):
    image = Image(elf)
    check(image.sha == digest, "unreviewed input ELF")
    with elf.open("rb") as stream:
        text = ELFFile(stream).get_section_by_name(".text").data()
    frame = runpy.run_path(str(ROOT / "tooling/firstlight_image.py"))["frame"]
    raw = frame(elf.read_bytes())
    check(raw == frame(elf.read_bytes()), "non-reproducible framing")
    entry, rx = inspect(raw, digest, text)
    check(image.entry == entry, "wrong reset")
    # No stack payload: the early trap check must run without a mapped stack.
    image.loads = [(addr, len(rx) if data else size, prot, rx if data else b"")
                   for addr, size, prot, data in image.loads]
    return image, raw, text


def verify(elf):
    account(elf)
    image, raw, text = built(elf)
    malformed = elf_controls(elf)
    corruptions = controls(raw, image.sha, text)
    early(image)
    image.loads = [(a, n, p, data or b"\xa5" * n) for a, n, p, data in image.loads]
    trace, _ = sequence()
    trial = Clocked(image, trace, RESET, (OK, OK, OK), PRESS + RELEASE)
    trial.run()
    check(len(trial.frames) == 3 and trial.claims == 1, "incomplete loaded application")
    print(f"{len(raw)} image bytes, {len(text)} RX bytes, {corruptions} damaged frames, "
          f"{malformed} malformed ELFs rejected, "
          f"three frames; SHA-256 {sha256(raw).hexdigest()}; offline only")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    verify(parser.parse_args().elf)
