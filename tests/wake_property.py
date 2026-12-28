"""A fresh RV32 CPU for each synchronous publication interruption."""
import json
from pathlib import Path
import sys

from air_rv32 import check
from airnet_rv32 import Slot
from network_dhcp import DISCOVER
from station_peers import frame
from wake_rv32 import Synchronous, WakeImage


def exercise(image, turn, mode, kind, token, fill):
    check(1 <= turn <= 16 and mode in (0, 1) and kind in range(3)
          and 0 <= token < 1 << 32 and 0 <= fill < 256, "bad inputs")
    wrong = token if token not in (0, turn) else turn+1
    fault = ("silent", "drop", wrong)[kind]
    # An unsupported EtherType: consumed and released once, no reply.
    packet = b"\xff"*6+b"\x02\0\0\0\0\x05\x88\xb5"
    slots = [Slot(i, packet + bytes([i]), accept=2, ticket=17+i) for i in range(16)]
    slots[turn-1] = Slot(turn-1, packet, complete=1, ticket=16+turn)
    run = Synchronous(image, slots, mode, fail_at=turn, fault=fault).run(fill, expect=2).complete()
    n = turn-1
    check(run.ingress == [(i, slots[i].packet) for i in range(n)]
          and run.releases == list(range(17, 17+n))
          and run.last_release == (16+n if n else 0), "early or missing ticket release")
    reports = [(i+1, mode, 0 if mode else 0xc000020a, 1) for i in range(n)]
    check(run.staged == ([(0, frame(DISCOVER, 2))] if n and mode else [])
          and run.retained == [mode]*n and run.receipts == [0]*n
          and run.sessions == [1]*n and run.reports == reports, "unexpected work or report")


if __name__ == "__main__":
    image = WakeImage(Path(sys.argv[1]))
    if sys.argv[2:] == ["--stream"]:
        for line in sys.stdin:
            args = json.loads(line)
            try:
                exercise(image, *args)
            except Exception as exc:
                print(json.dumps([args, repr(exc)]), flush=True)
            else:
                print(json.dumps([args, None]), flush=True)
    else:
        exercise(image, *map(int, sys.argv[2:]))
