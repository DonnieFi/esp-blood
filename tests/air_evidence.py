"""Isolated evidence mutations: verify that these specific mismatches cannot pass."""
from io import BytesIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from elftools.elf.elffile import ELFFile

from air_rv32 import AirImage, audit, check


def change(before, old, new):
    check(before.count(old) == 1, "mutation target")
    return before.replace(old, new)


def flip(before, offset):
    return before[:offset] + bytes([before[offset] ^ 1]) + before[offset+1:]


def reject(out, file, modified, reason, verifier=audit.inspect):
    path = out / file
    original = path.read_bytes()
    check(original != modified, "empty mutation")
    try:
        path.write_bytes(modified)
        verifier(out)
    except ValueError as exc:
        check(str(exc) == reason, f"wrong refusal: {exc!s} vs {reason}")
    else:
        raise AssertionError("accepted " + reason)
    finally:
        path.write_bytes(original)


def exercise(source):
    AirImage(source)
    with TemporaryDirectory() as location:
        out = Path(location)
        for name in json.loads((source / "provenance.json").read_text())["sha256"]:
            (out / name).write_bytes((source / name).read_bytes())
        audit.inspect(out)
        for file, old, new, reason in (
            ("esp_app_main.ll", b"declare i32 @wifi_rt_poll_rx(ptr,", b"declare i32 @wifi_rt_poll_rx(i32,",
             "caller ABI"),
            ("air.ll", b"i64 @wifi_rt_now_ms()", b"i32 @wifi_rt_now_ms()", "port ABI"),
            ("machine.ll", b"i32 @lab_complete(i32 %arg_0)", b"i32 @lab_complete(ptr %arg_0)", "port ABI"),
            ("air.ll", b"dso_local i64 @wifi_rt_now_ms()", b"dso_local fastcc i64 @wifi_rt_now_ms()",
             "port calling convention"),
            ("esp_app_main.ll", b"declare i64 @wifi_rt_now_ms()", b"declare fastcc i64 @wifi_rt_now_ms()",
             "port calling convention"),
            ("esp_app_main.ll", b"call i64 () @wifi_rt_now_ms()", b"call fastcc i64 () @wifi_rt_now_ms()",
             "call-site convention"),
            ("air.map", b"machine.o:(.text.start)", b"other.o:(.text.start)", "unknown or repeated contribution"),
            ("disassembly.txt", b"40800000: 30047073", b"40800000: 300470f3", "instruction encoding"),
        ):
            reject(out, file, change((out/file).read_bytes(), old, new), reason)

        for name in ("linked.bc", "machine.ll", "machine.o"):
            reject(out, name, flip((out / name).read_bytes(), 1), "replay drift: " + name, audit.relink)
        raw = (out / "air.elf").read_bytes()
        elf = ELFFile(BytesIO(raw))
        first_rw, = [i for i, s in enumerate(elf.iter_segments()) if s["p_type"] == "PT_LOAD" and s["p_flags"] == 6]
        flags = elf["e_phoff"] + first_rw * elf["e_phentsize"] + 24
        check(raw[flags] == 6, "ELF32 data permissions")
        reject(out, "air.elf", flip(raw, flags), "unsupported executable span")
        readonly = raw[:flags] + b"\x04" + raw[flags+1:]
        reject(out, "air.elf", readonly, "unexpected permissions or region")
        reject(out, "air.elf", flip(raw, elf.get_section_by_name(".rodata")["sh_offset"]), "unexpected constants")
        altered = flip(raw, elf.get_section_by_name(".text")["sh_offset"] + 46)
        reject(out, "air.elf", altered, "relocation replay")
        reject(out, "air.elf", altered, "air link drift", audit.relink)
        audit.inspect(out)
        audit.relink(out)
    print("air: 16 negative controls refused, unmodified evidence still accepted")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]))
