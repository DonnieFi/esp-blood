"""Small, independent transcript for one read-only survey and one USB submission."""
import sys
from binascii import crc_hqx
from hashlib import sha256
from pathlib import Path

from app_frame import built
from beacon_rv32 import CAUSE, CONF, ENA, GATE, RAW, STATE, TX
from firstlight_rv32 import check
from rom_watch import CFG, DELAY, HOLD, LOCK
from supervised_clock import CTRL, GATES
from supervised_cpu import QUIET, Trace, early

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tooling"))
from firstlight_signal import decode

SHA = "e3d0c7bc7e48bb97947b93035db69954bd27d807c07ab1c6c84b1d533a89d9ce"
FRAME = "3adbc30393045a28f2e2387cbe9ccb3b1ce4b6b4f5351126f0f95ee9ed1500e5"


def capture(cause=1, delay=0, config=0xC007EA00, hold=612000, old=7, last=8):
    header = f"FL2:{cause:02X}{delay:X}{config:08X}{hold:08X}{old:012X}{last:012X}".encode()
    record = header + f"{crc_hqx(header, 0xffff):04X}\n".encode()
    half = [("r", a, word) for a, word in (
        (CTRL+12, old & 0xFFFFFFFF), (CTRL+16, old >> 32),
        (CTRL+4, last & 0xFFFFFFFF), (CTRL+8, last >> 32), (CTRL, 0))]
    survey = QUIET + GATES + [
        ("r", 0x600B0404, 0x7FF), ("r", 0x600B040C, 0), ("r", CAUSE, cause),
        ("r", 0x600B0980, 0), ("r", DELAY, delay << 16), ("r", LOCK, 0),
        ("r", CFG, config), ("r", HOLD, hold),
    ] + half * 2 + [("r", CFG, config), ("r", HOLD, hold), ("r", LOCK, 0)] + QUIET
    packet = []
    for i, b in enumerate(record + b"\0"):
        packet += [("r", GATE, 1), ("r", ENA, 0)]
        if not i:
            packet.append(("r", RAW, 8))
        packet += [("r", STATE, 1 + 4*i), ("r", CONF, 2),
                   ("w", TX, b) if b else ("w", CONF, 1)]
    return survey, packet, record


def reject(data):
    try:
        decode(data)
    except ValueError:
        return
    raise RuntimeError("accepted malformed report")


def verify(elf):
    image, raw, text = built(elf, SHA)
    check(len(text) == 1806 and len(raw) == 65648 and sha256(raw).hexdigest() == FRAME,
          "unexpected framed application")
    early(image)
    for row in [(1, 0, 0xC007EA00, 612000, 7, 8), (33, 1, 0, 0, 0, 0),
                (1, 2, 0x12345678, 0x89ABCDEF, 0xABCDFFFF1234, 0xABCE00000021),
                (33, 3, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFFFFFF, 1)]:
        survey, packet, record = capture(*row)
        Trace(image, survey + packet).run(108)
        d = decode(b"ESP-ROM:boot\r\nrst:0x1\r\n" + record)
        check(decode(record) == d, "missing or changed bare record")
        cause, delay, config, hold, old, last = row
        check(d == {"cause": 1, "core_reset_flag": cause >> 5, "delay_selector": delay,
                    "config0": f"0x{config:08x}", "stage0_hold": hold, "rtc_buf1": old,
                    "rtc_buf0": last, "increasing": last > old}, "decoded values")
    survey, packet, record = capture()
    for i in range(len(record)):
        reject(record[:i])
        reject(record[:i] + bytes([record[i] ^ 1]) + record[i+1:])
    for bad in (record + record, record + b"rst:0x10\n", b"rst:0x1\nrst:0x1\n" + record,
                b"FL2:bad\n" + record, b"old" + record, b"x"*8192 + b"\n" + record):
        reject(bad)
    for addr, value, code in [(CAUSE, 16, 101), (LOCK, 1, 102), (CTRL+16, 65536, 103),
                              (CTRL+8, 65536, 103), (CTRL+12, 1, 103), (CFG, 0, 104)]:
        positions = [i for i, (_, a, _) in enumerate(survey) if a == addr]
        i = positions[-1 if addr in (CTRL+12, CFG) else 0]
        Trace(image, survey[:i] + [("r", addr, value)]).run(code)
    count = 0
    for i, (_, addr, word) in enumerate(packet):
        if addr == STATE:
            Trace(image, survey + packet[:i] + [("r", STATE, word + 4)]).run(
                107 if count == 52 else 106)
            count += 1
    check(count == 53, "missing final cursor")
    print("4 USB submissions, 6 survey stops, 53 cursor stops and 110 bad captures checked.")
    print("No device or watchdog service. Example only:", record.decode().strip())


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
