"""Field-level bit sweep and Tear worker for the compiled Flight contract."""
import gc
import json
import sys
from pathlib import Path

from duet_contract import check
from flight_contract import HEADER, Inputs
from flight_rv32 import ORIGIN, execute


def trial(inputs, field, bits, fill):
    check(0 <= field < 14 and 0 < bits <= 0xffffffff and 0 <= fill <= 255, "case out of range")
    if field < 12:
        addr, mask, count = HEADER+field*4, bits, field+1
    else:
        addr, mask, count = ORIGIN[-1], ((bits-1) % 255+1) << (16+8*(field-12)), 13
    # Disturb before the first load. The guest must stop at exactly the
    # first changed field, not after the checksum pass or a partial copy.
    seen = execute(inputs, edits=[(0, addr, mask)], fill=fill)
    check((seen.result, seen.stores, seen.index, seen.loads) == (1, 0, count, count), "field escaped")


def sweep(inputs):
    count = 0
    for field in range(14):
        for bit in range(32 if field < 12 else 8):
            trial(inputs, field, 1 << bit, (field*61 + bit) & 255)
            count += 1
        gc.collect()
    check(count == 400, "incomplete sweep")
    print("400 single-bit changes refused on the changed word with zero destination stores.")


def stream(inputs):
    for n, line in enumerate(sys.stdin, 1):
        args = json.loads(line)
        try:
            trial(inputs, *args)
            error = None
        except AssertionError as exc:
            error = repr(exc)
        print(json.dumps([args, error]), flush=True)
        if n % 16 == 0:
            gc.collect()


if __name__ == "__main__":
    pair = Inputs(Path(sys.argv[1]), Path(sys.argv[2]))
    if sys.argv[3:] == ["--stream"]:
        stream(pair)
    else:
        check(not sys.argv[3:], "unknown mode")
        sweep(pair)
