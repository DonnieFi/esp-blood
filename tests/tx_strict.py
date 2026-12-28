"""Replay the strict control's observable scheduling blind spot on the first frame."""
import argparse
from pathlib import Path

from supervised_tx import (ACK, DARK, LIT, Image, Wire, boot, check, down, poll, prepared,
                           sample, transfer, wired)


def cadences():
    for period in (32, 48, 64, 80, 96, 128, 160, 256, 384, 512):
        for phase in (0, period // 4, period // 2, period * 3 // 4):
            yield period, phase


def sweep(elf):
    image = Image(elf)
    outcomes = []
    for rate, phase in cadences():
        # START at the midpoint of the 40-tick bracket. The scripted
        # status changes at the first tick not earlier than completion.
        sent = 37550
        finish = sent - 20 + 5402
        t = sent
        ops = boot() + prepared(33000, DARK) + sample(sent)
        while t + phase < finish:
            ops += poll(t + rate)
            t += rate
        ops += poll(t + rate, 1, 49)
        if t - sent < 5402:
            Wire(image, ops + down(True)).run(24)
            outcomes.append(24)
        else:
            tail = ACK + wired() + transfer(48000, LIT) + transfer(63000, DARK)
            Wire(image, ops + tail + down()).run(0)
            outcomes.append(0)
    check(outcomes.count(0) == 15 and outcomes.count(24) == 25, "control changed")
    print("Strict dark-frame control: 15/40 accepted; 25 ambiguous observations rejected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("elf", type=Path)
    sweep(parser.parse_args().elf)
