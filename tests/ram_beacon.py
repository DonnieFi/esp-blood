"""ROM to the unchanged six-byte beacon, with actual host queue consumption modeled."""
from pathlib import Path
import sys

from beacon_console import STOPS, expected
from beacon_rv32 import CONF, ENA, GATE, PACKETS, RAW, SHA, STATE, TX
from firstlight_rv32 import END, SRAM, Rejected, check, rv, uc
from ram_copy import Copy
from ram_peer import REPLIES, Peer, Plan
from ram_select import Port
from rom_beacon import Application, AppStack  # Includes the unchanged direct beacon registration.
from rom_load import SAMPLES
from rom_main import BASE, PLIC
from rom_reset import SP
from supervised_cpu import QUIET


class Report(Copy):
    def __init__(self, rom, peer, fill, *, slc=True, mode="ready"):
        super().__init__(rom, peer, fill, slc=slc)
        self.mode, self.sent = mode, 0
        self.app = Application(self.m, peer.plan.app, SHA)
        self.stack = AppStack(self.m, peer.plan.app.stack_top)
        if slc:
            check(mode == "ready", "wrong refusal profile")
            self.app.expected, self.app.code = [("r", PLIC, 2)], 70
        else:
            self.app.expected, self.app.code = expected(mode, peer.flag)
        # Additional modeled idle samples. Do not overwrite ROM state.
        for _, a, _ in QUIET[1:]:
            self.words.setdefault(a, SAMPLES[a])
        self.words.setdefault(GATE, int(mode != "clock"))
        self.words.setdefault(ENA, 8 if mode == "enabled" else 0)
        self.m.hook_add(uc.UC_HOOK_BLOCK, self.in_app, None, SRAM, END-1)

    def in_app(self, m, pc, size, arg):
        check(self.called and SRAM <= pc < pc+size <= SRAM+782, "unexpected application block")
        if not self.stack.live:
            self.entry()
            self.snapshot = self.words.copy()
            self.stack.live = True

    def rom_block(self, *args):
        check(not self.called, "returned to ROM")
        super().rom_block(*args)

    def rom_read(self, *args):
        check(not self.called, "ROM data after transfer")
        super().rom_read(*args)

    def memory(self, *args):
        if not self.called:
            return super().memory(*args)
        check(self.stack.live, "memory access before entry")
        # AppStack checks every SRAM operand for bounds and initialization.

    def read(self, m, offset, size, page):
        if not self.called:
            return super().read(m, offset, size, page)
        a, port = page+offset, self.port
        check(self.stack.live and not self.sent, "unexpected app read")
        if a == RAW:
            value = 8 if self.mode != "no-empty" and not port.fifo and port.pending is None else 0
        elif a == STATE:
            value = 1+4*len(port.fifo)
            if self.mode == "stale" and len(port.fifo) == 6:
                value -= 4
        elif a == CONF:
            busy = self.mode == f"busy{len(port.fifo)}" or port.pending is not None
            value = 0 if busy else 2
        else:
            value = self.words[a]
        return self.app.sample(a, size, value)

    def write(self, m, offset, size, value, page):
        if not self.called:
            return super().write(m, offset, size, value, page)
        a = page+offset
        check(self.stack.live and not self.sent and a in (TX, CONF), "unexpected peripheral write")
        self.app.access("w", a, size, value)
        if a == TX:
            self.port.put(value)
        else:
            check(value == 1, "unexpected USB request")
            self.sent += 1
            if self.mode != "lost-submit":
                self.port.submit()

    def run(self):
        m, port, peer = self.m, self.port, self.peer
        m.emu_start(BASE, 0, count=300000, timeout=12_000_000)
        self.app.complete()
        check(not m.query(uc.UC_QUERY_TIMEOUT) and self.stack.live and self.stack.written
              and self.words == self.snapshot and peer.marker is None
              and m.reg_read(SP) == self.stack.top and m.reg_read(rv.UC_RISCV_REG_MIE) == 0
              and not (m.reg_read(rv.UC_RISCV_REG_MSTATUS) & 8)
              and m.reg_read(rv.UC_RISCV_REG_MTVEC) == self.app.image.sym["trap"],
              "unexpected park, register mutation or premature receipt")
        packet = PACKETS[peer.flag]
        if self.slc or self.mode in STOPS:
            length = 0 if self.slc else STOPS[self.mode][0]
            check(not self.sent and port.pending is None and port.fifo == packet[:length]
                  and tuple(port.submitted) == REPLIES, "wrong refusal prefix")
        elif self.mode == "lost-submit":
            check(self.sent == 1 and port.pending is None and port.fifo == packet
                  and tuple(port.submitted) == REPLIES, "lost flush miscounted")
        else:
            check(self.sent == 1 and port.pending == packet and not port.fifo
                  and tuple(port.submitted) == REPLIES+(packet,), "missing app packet")
        return self


class Unread(Port):
    """Fault model: the host does not consume the last ROM packet."""
    def take(self, *, app=False):
        if len(self.peer.consumed) != 14:
            super().take(app=app)


def lost_ack(rom, plan, fill):
    peer = Peer(plan)
    boot = Report(rom, peer, fill)
    boot.port = Unread(peer)
    try:
        boot.run()
    except Rejected as exc:
        check(str(exc) == "incomplete transcript" and len(peer.consumed) == 14
              and boot.port.pending == REPLIES[-1] and peer.marker is None
              and not boot.stack.live, "wrong missing-ack guard")
    else:
        raise AssertionError("missing final ROM response was accepted")


def exercise(rom, plan):
    refused, received, faults, stopped = set(), set(), set(), set()
    for flag in (0, 1):
        for fill in (0xa5, 0x5a):
            refusal = Report(rom, Peer(plan, flag=flag), fill).run()
            check(refusal.app.result == 70 and refusal.app.index == 1, "SLC refusal")
            refused.add((flag, fill))
            for mode in ("ready", "lost-submit", "busy0", "busy6", "stale", "no-empty"):
                peer = Peer(plan, flag=flag)
                trial = Report(rom, peer, fill, slc=False, mode=mode).run()
                if mode == "ready":
                    # The guest already parked. A separate host dequeue is required.
                    check(trial.app.result == 74+flag and peer.marker is None, "early success")
                    trial.port.take(app=True)
                    check(peer.marker == PACKETS[flag] and trial.port.pending is None, "no receipt")
                    received.add((flag, fill))
                else:
                    check(peer.marker is None, "phantom receipt")
                    faults.add((flag, fill, mode))
    for fill in (0xa5, 0x5a):
        lost_ack(rom, plan, fill)
        stopped.add(fill)
    pairs = {(flag, fill) for flag in (0, 1) for fill in (0xa5, 0x5a)}
    modes = {"lost-submit", "busy0", "busy6", "stale", "no-empty"}
    check(refused == received == pairs and stopped == {0xa5, 0x5a}
          and faults == {(f, s, m) for f, s in pairs for m in modes}, "report coverage")
    print(len(refused), "normal SLC refusals,", len(received), "contrast receipts,",
          len(faults), "contrast faults,", len(stopped), "observer stops")


if __name__ == "__main__":
    exercise(Path(sys.argv[1]), Plan(Path(sys.argv[2])))
