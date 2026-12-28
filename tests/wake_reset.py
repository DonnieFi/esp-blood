"""Cold and retained-page controls on original ROM instructions. No live interfaces."""
from pathlib import Path
import sys

from air_rv32 import END as PAGE, PENDING, TOP, TX, TX_LEN, check, word
from airnet_rv32 import OFFER, Slot, response
from lease_contract import LeaseImage
from network_dhcp import DISCOVER
from rom_wake import Cold, LEASE, Retained, frame
from wake_capsule import Fixture, verify
from wake_rv32 import Synchronous, WakeImage

WAKE = Fixture(26388, "8e7fccc4d464ee0b986ef3f1a70148a60f5ce9d456fdbea4a4b65ad500258773",
               29774, "12e5022ec9b11aba021d77596939fd1143fc98abce558eccc0f689578b97a254",
               "81482392efe344ae67913c46d7df474f37c6b5834d4e28dcf060143162543ff7")


def retained(rom, base, image, fill):
    turns = [Slot(0)]
    expected = [(0, frame(DISCOVER, 2))]
    previous = Cold(rom, Synchronous(image, turns), WAKE, fill ^ 255)
    check(previous.observe().complete().staged == expected, "missing live source")
    page = bytes(previous.m.mem_read(PAGE, 4096))
    for seed in (page, page[:48]+bytes(40)+page[88:]):
        # Exact same pre-reset input, including a stale matching response.
        old = Cold(rom, Retained(base, turns), LEASE, fill, seed).observe()
        check(old.staged == expected, "reference no longer stages")
        boot = Cold(rom, Synchronous(image, turns, fail_at=1), WAKE, fill, seed)
        refused = boot.observe(2).complete()
        check(refused.cleared == [1] and refused.calls == {"lab_begin": 1, "wifi_rt_get_mac": 1}
              and not refused.staged and not refused.attempts and not refused.last_release
              and boot.m.mem_read(PAGE, 4096) == seed[:88]+bytes(4)+seed[92:],
              "passive page caused activity")
    dishonest = Synchronous(image, turns, fail_at=1, fault="echo-only")
    replay = Cold(rom, dishonest, WAKE, fill, page).observe().complete()
    check(replay.staged == expected and replay.cleared == [1], "live echo limitation not reproduced")


class Held(Synchronous):
    @staticmethod
    def state(m):
        # Include all port metadata, RX/TX copies and previously published report words.
        return bytes(m.mem_read(TOP, PAGE-TOP)), bytes(m.mem_read(PAGE+48, 40))

    def opened(self, m, value):
        if value == 2:
            packet = frame(DISCOVER, 2)
            check(word(m, PENDING) == 1 and word(m, TX_LEN) == len(packet)
                  and m.mem_read(TX, len(packet)) == packet, "nothing held at second OPEN")
            self.before = self.state(m)
        super().opened(m, value)


def held(rom, image, fill):
    packet = response(OFFER)
    turns = [Slot(0, accept=2), Slot(10, packet, complete=1, ticket=47)]
    for fault in ("silent", "drop", 1):
        boot = Cold(rom, Held(image, turns, fail_at=2, fault=fault), WAKE, fill)
        run = boot.observe(2).complete()
        check(run.before == run.state(boot.m) and run.cleared[-1] == 1 and run.retained == [1]
              and run.receipts == [0] and not run.last_release and not run.ingress
              and not run.calls["lab_complete"] and not run.calls["lab_ingress"],
              "unpublished descriptor consumed")
    live = Cold(rom, Held(image, turns), WAKE, fill).observe().complete()
    check(live.receipts == [0, 1] and live.last_release == 47 and live.ingress == [(1, packet)]
          and live.retained == [1, 0] and len(live.staged) == 2, "valid completion or RX release")


def malformed(rom, image, fill):
    # Code 2 alone cannot identify the failure. An acknowledged descriptor
    # with a ticket but no bytes reaches ingress and releases that ticket.
    for fault in ("drop", 2, None):
        run = Synchronous(image, [Slot(0, ticket=91)], fail_at=1 if fault else None, fault=fault)
        Cold(rom, run, WAKE, fill).observe(2)
        check(not run.staged and not run.polls and not any(run.reads), "malformed input polled")
        if fault:
            run.complete()
            check(not run.last_release and not run.calls["lab_ingress"], "early release")
        else:
            check(run.phase == "active" and run.echoes == run.opens == [1] and run.receipts == [0]
                  and run.calls["lab_ingress"] == 1 and run.last_release == 91,
                  "acknowledged malformed descriptor not released")


def exercise(rom, base, image):
    verify(image, WAKE)
    for fill in (0xa5, 0x5a):
        for seed in (0, fill):
            raw = bytes([seed])*4096
            idle = Cold(rom, Synchronous(image, []), WAKE, fill, raw)
            run = idle.observe(1)
            check(not run.calls and run.headers == [0, 4] and idle.m.mem_read(PAGE, 4096) == raw,
                  "invalid header")
        retained(rom, base, image, fill)
        held(rom, image, fill)
        malformed(rom, image, fill)
        print(f"{fill:#x}: 15 boots. Identical stale pages, echo-only limit, held TX and malformed ticket.")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), LeaseImage(Path(sys.argv[2])), WakeImage(Path(sys.argv[3])))
