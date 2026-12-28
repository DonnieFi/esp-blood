"""Count instruction callbacks by phase, not hardware cycles or elapsed time."""
import sys
from hashlib import sha256
from pathlib import Path
from struct import Struct

from duet_contract import check, uc
from flight_contract import APP, BASE, Inputs
from rom_duet import Boot
from rom_flight import Flight


def trace(boot):
    counts = [0, 0, 0]
    app = sha256()
    encode = Struct("<IB").pack

    def observe(m, pc, size, _):
        if pc < APP:
            counts[0] += 1
        elif pc >= BASE:
            counts[1] += 1
        else:
            counts[2] += 1
            app.update(encode(pc, size))

    boot.m.hook_add(uc.UC_HOOK_CODE, observe)
    boot.observe()
    return tuple(counts), app.hexdigest()


def compare(rom, pair):
    for fill in (0x5a, 0xa5):
        direct, a = trace(Boot(rom, pair.app, fill))
        staged, b = trace(Flight(rom, pair, fill))
        check(a == b and direct[2] == staged[2] > 0, "different application path")
        check(a == "1d1237884ba0eb6b6612c83d5a541be85d0ac9048be4bb5adf6d3e266c26d7db"
              and direct == (201409, 0, 2457939) and staged == (206069, 3297806, 2457939),
              "unexpected instruction counts or application trace")
        print(fill, direct, staged, b, "extra steps", sum(staged)-sum(direct), flush=True)


if __name__ == "__main__":
    compare(Path(sys.argv[1]), Inputs(Path(sys.argv[2]), Path(sys.argv[3])))
