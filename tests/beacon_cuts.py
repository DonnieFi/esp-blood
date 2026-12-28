"""Supply traps at the application stores after a real ROM and relay transfer."""
from pathlib import Path
import sys

from beacon_rv32 import CONF, PACKETS, TX
from beacon_stage import Pair
from c6_rom import BASE as RESET
from firstlight_rv32 import check, uc
from rom_beacon import Joined
from rom_reset import PC
from startup import verify as startup


def cut(rom, pair, fill, flag, count):
    boot = Joined(rom, pair, fill, flag)
    image, m, usb = pair.app, boot.m, boot.console
    # Before a data store (0..5), before WR_DONE (6), or after it (7).
    at = image.sym["esp_mmio_write32"] + (2 if count == 7 else 0)

    def before(m, *_):
        if len(usb.app_data) + usb.app_flush == count:
            m.emu_stop()

    m.hook_add(uc.UC_HOOK_CODE, before, None, at, at)
    m.emu_start(RESET, 0, count=250000, timeout=8_000_000)
    check(not m.query(uc.UC_QUERY_TIMEOUT) and m.reg_read(PC) == at and boot.witness.arrived
          and boot.app.entered and boot.app.result is None and boot.stack.live, "missed cut")
    addr = CONF if count >= 6 else TX
    if count == 7:
        check(boot.app.primitive is None and boot.app.index == 42, "flush did not retire")
    else:
        check(boot.app.primitive == ("esp_mmio_write32", addr), "missed store")
    prefix = PACKETS[flag][:count]
    completed = count == 7

    def retained():
        check(usb.app_data == prefix and usb.app_flush == int(completed)
              and usb.drained == usb.requests and boot.words == boot.snapshot,
              "unexpected USB traffic")
        check(usb.pending == (prefix if completed else None)
              and usb.fifo == (b"" if completed else prefix), "unexpected FIFO")

    retained()
    if not completed:
        # The handler really runs; the emulator supplies delivery, not the CPU.
        startup.fault(m, image, 7, addr)
        check(m.reg_read(PC) == image.sym["fault_park"] and boot.app.result is None,
              "handler did not stop")
        retained()


def verify(rom, stage, app):
    pair = Pair(stage, app)
    for fill, flag in ((0xa5, 0), (0x5a, 1)):
        for count in range(8):
            cut(rom, pair, fill, flag, count)
    print("14 supplied store faults and 2 post-flush observation cuts. No implicit cleanup.")


if __name__ == "__main__":
    verify(*map(Path, sys.argv[1:]))
