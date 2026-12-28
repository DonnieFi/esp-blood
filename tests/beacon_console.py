"""Conditional USB Serial/JTAG model. No endpoint or serial port is opened."""
from beacon_rv32 import CONF, ENA, GATE, PACKETS, RAW, STATE, TX, line
from firstlight_rv32 import check
from rom_main import UART

SAMPLES = {GATE, ENA, RAW, STATE, CONF}
# Independently specified first failing sample: transmit offset, address, value.
STOPS = {"clock": (0, GATE, 0), "enabled": (0, ENA, 8), "no-empty": (0, RAW, 0),
         "uncommitted": (0, STATE, 73), "pending": (0, CONF, 0), "stale": (6, STATE, 21)}
STOPS.update({f"busy{i}": (i, CONF, 0) for i in range(7)})
# Equally favorable register values, but the first write would be unsafe.
OBSERVER_ONLY = {"unknown-owner", "false-free"}


def expected(mode, flag):
    ops = line(1 + 32*flag)
    if mode in STOPS:
        n, target, value = STOPS[mode]
        writes = 0
        for i, (op, addr, _) in enumerate(ops):
            if op == "w":
                writes += 1
            elif addr == target and writes == n:
                return ops[:i] + [("r", addr, value)], 72 if not n else 73
        raise AssertionError("unknown failure position")
    check(mode in OBSERVER_ONLY | {"ready", "lost-submit"}, "unknown mode")
    return ops, 74 + flag


class Console:
    """Shadow the actual ROM bus before allowing any application traffic."""
    def __init__(self, mode, flag):
        self.mode, self.flag = mode, flag
        self.fifo = bytearray()
        self.pending = None
        self.drained = []
        self.requests = []
        self.app_data = bytearray()
        self.app_flush = 0
        self.live = False

    def consume(self):
        # A scripted host read, never inferred just from a WR_DONE or EMPTY bit.
        check(self.pending is not None and not self.fifo, "no pending ROM packet")
        self.drained.append(self.pending)
        self.pending = None

    def inherit(self, main, loader, *, direct):
        check(not self.live and not self.requests, "second handoff")
        room = False
        for op, addr, value, _ in main + loader:
            if addr == CONF and op == b"r":
                check(not room and value == 2, "unexpected ROM readiness")
                if self.pending is not None:
                    self.consume()
                room = True
            elif addr == TX:
                check(op == b"w" and room and self.pending is None and
                      len(self.fifo) < 63 and 0 <= value < 256, "bad ROM byte")
                self.fifo.append(value)
                room = False
            elif addr == CONF:
                check(op == b"w" and value == 1 and self.fifo and not room
                      and self.pending is None, "bad ROM flush")
                self.pending = bytes(self.fifo)
                self.requests.append(self.pending)
                self.fifo.clear()
        sizes = [26, 19, 50, 12, 23, 27] + ([] if direct else [27]) + [18]
        uart = bytes(v for op, a, v, _ in main + loader if op == b"w" and a == UART)
        check(list(map(len, self.requests)) == sizes and b"".join(self.requests) == uart
              and self.pending == self.requests[-1] and self.drained == self.requests[:-1]
              and not self.fifo and not room, "incomplete ROM packet stream")
        if self.mode == "uncommitted":
            # Model loss of only the final strobe: bytes remain, room is true.
            self.fifo.extend(self.pending)
            self.pending = None
        elif self.mode not in ("pending", "false-free"):
            self.consume()
        self.live = True

    def sample(self, addr):
        check(self.live and addr in SAMPLES and not self.app_flush, "unexpected console read")
        if addr == GATE:
            return 0 if self.mode == "clock" else 1
        if addr == ENA:
            return 8 if self.mode == "enabled" else 0
        if addr == RAW:
            return 0 if self.mode == "no-empty" else 8  # may be latched
        if addr == STATE:
            cursor = len(self.fifo)
            if self.mode == "stale" and cursor == 6:
                cursor -= 1
            return 1 | (cursor << 2)
        if self.mode == "false-free":
            return 2
        return 0 if self.pending is not None or self.mode == f"busy{len(self.fifo)}" else 2

    def submit(self, addr, value):
        check(self.live and self.mode != "unknown-owner", "unproved writer")
        check(self.pending is None and self.drained == self.requests, "undrained ROM")
        check(not self.app_flush and self.fifo == self.app_data, "alien prefix")
        if addr == TX:
            check(len(self.fifo) < 6 and 0 <= value < 256, "report overflow")
            self.app_data.append(value)
            self.fifo.append(value)
        else:
            check(addr == CONF and value == 1 and self.fifo == PACKETS[self.flag], "mixed packet")
            self.app_flush += 1
            if self.mode != "lost-submit":
                self.pending = bytes(self.fifo)
                self.fifo.clear()

    def finish(self, code):
        packet = PACKETS[self.flag]
        if self.mode in STOPS:
            n = STOPS[self.mode][0]
            check(code == (73 if n else 72) and not self.app_flush and self.app_data == packet[:n],
                  "wrong stop prefix")
            prior = self.requests[-1]
            check(self.fifo == (prior if self.mode == "uncommitted" else packet[:n])
                  and self.pending == (prior if self.mode == "pending" else None),
                  "unexpected console side effect")
            return
        check(code == 74+self.flag and self.app_data == packet and self.app_flush == 1 and
              self.drained == self.requests, "wrong report")
        if self.mode == "lost-submit":
            check(self.pending is None and self.fifo == packet, "strobe should be lost")
        else:
            check(self.pending == packet and not self.fifo, "no submitted packet")
