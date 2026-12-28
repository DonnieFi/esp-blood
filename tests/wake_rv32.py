"""Synchronous turn protocol observer for compiled Blood, not a radio driver."""
from struct import pack
from subprocess import check_output

import unicorn as uc

from air_rv32 import AirImage, END as PAGE, PC, check, word
from airnet_rv32 import Run

PUBLISHED = PAGE + 88


class WakeImage(AirImage):
    def __init__(self, out):
        super().__init__(out, "wake")
        parts = sorted(p.name for p in out.glob("part-*.ll"))
        check(parts == [f"part-{i}.ll" for i in range(4)], "user shards")
        check(check_output(["llvm-link", *parts, "-S", "-o", "-"], cwd=out) == (out / "ether.ll").read_bytes(),
              "wake shard replay")
        self.poll, = [v for k, v in self.sym.items() if ".NetStack.poll_" in k]


class Synchronous(Run):
    """Respond only in the OPEN store hook. No access other than echo before acceptance."""
    def __init__(self, image, turns, mode=1, *, fail_at=None, fault="silent"):
        super().__init__(image, turns, mode)
        self.fail_at, self.fault = fail_at, fault
        self.phase = "header"
        self.headers, self.opens, self.cleared, self.echoes = [], [], [], []

    def entry(self, m, pc, width, name):
        if self.phase != "active":
            check(self.phase == "header" and name in ("lab_begin", "wifi_rt_get_mac"),
                  "port operation before publication")
        super().entry(m, pc, width, name)

    def opened(self, m, value):
        check(self.phase == "cleared" and word(m, PUBLISHED) == 0 and value == len(self.opens)+1,
              "missing clear or wrong turn")
        self.opens.append(value)
        self.phase = "open"
        fault = self.fault if self.fail_at == value else None
        if fault == "silent":
            return
        if fault == "echo-only":
            # Deliberately dishonest live producer. This protocol cannot detect it.
            self.index += 1
            self.current = self.turns[self.index]
            self.clocks.append(0)
            self.reads.append(0)
        else:
            super().opened(m, value)
        if fault == "drop":
            return
        if isinstance(fault, int):
            check(0 < fault < 1 << 32 and fault != value, "bad wrong-echo fixture")
            value = fault
        else:
            check(fault in (None, "echo-only"), "unknown producer")
        # Host memory writes are synchronous here. Never publish before the payload.
        m.mem_write(PUBLISHED, pack("<I", value))

    def mailbox(self, m, access, addr, size, value, arg):
        read, off = access == uc.UC_MEM_READ, addr-PAGE
        if addr == PUBLISHED:
            op = "read" if read else "write"
            check(size == 4 and m.reg_read(PC) == self.image.sym["esp_mmio_"+op+"32"],
                  "publication access")
            if read:
                check(self.phase == "open", "reply without OPEN")
                echo = word(m, addr)
                self.echoes.append(echo)
                self.phase = "active" if echo == self.opens[-1] else "refused"
            else:
                check(self.phase in ("header", "ended") and self.headers == [0, 4] and value == 0
                      and len(self.reports) == len(self.opens), "clear outside turn")
                self.cleared.append(word(m, addr))
                self.phase = "cleared"
            return
        if off in (0, 4):
            check(read and self.phase == "header" and off == 4*len(self.headers), "header sequence")
            self.headers.append(off)
        elif off == 8:
            check(not read and self.phase == "cleared", "OPEN without clear")
        else:
            check(self.phase == "active", "descriptor, completion or output before fresh echo")
        super().mailbox(m, access, addr, size, value, arg)
        if not read and off == 80:
            self.phase = "ended"

    def complete(self):
        n = self.fail_at if self.fail_at is not None else len(self.turns)
        failed = self.fail_at is not None and self.fault != "echo-only"
        done = n-int(failed)
        check(1 <= n <= len(self.turns) and self.opens == list(range(1, n+1))
              and len(self.cleared) == len(self.echoes) == n
              and self.echoes[:done] == self.opens[:done]
              and self.phase == ("refused" if failed else "ended"), "response order or count")
        check(len(self.reports) == self.polls == len(self.receipts) == done
              and self.calls["lab_tick"] == self.calls["wifi_rt_now_ms"] == done
              and self.clocks[:done] == [1]*done and not any(self.clocks[done:]+self.reads[done:]),
              "accepted turn accounting")
        if failed:
            expected = self.fault if isinstance(self.fault, int) else 0
            check(self.echoes[-1] == expected, "wrong rejection")
        return self
