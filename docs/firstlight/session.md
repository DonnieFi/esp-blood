# First Light · one supervised session

**Simulator only. Not installable.** One RV32 program now runs the
[entry](supervised.md), [clocks](dual-clock.md), [watchdog](watchdog.md),
[pin handoff](ownership.md) and [paced RMT driver](pacing.md) together.
There is no OS, C runtime, radio library or SDK startup object linked
into this app. It still has target-specific LLVM and assembly instructions.
The ESP-IDF bootloader is a **different program**.

The [test root](../../firmware/supervised/probes/session.blood) reads
four simulated words above the linked RAM window at `0x40810000`:
evidence mask, low and high halves of the LP time origin, and budget.
It is neither a trusted mailbox nor a real SDK interface. No production
loader is assumed to supply it. Uninitialized SRAM is not evidence.
No test permission to touch a board is implied.

## Finite contract

1. Require two quiet CPU snapshots and qualify the two time bases.
   The grant is single-use. Require **40,960 LP ticks of headroom**
   in addition to 16,384 ticks reserved. Refresh the clock and watchdog
   state before claiming the pins and again before setup. A late grant
   cannot start a new session.
2. Connect while low and send one checked OFF. Arm only after a stable
   release on GPIO9. Accept one stable press and one stable release.
   Transfer only on those transitions. The [policy](../../firmware/supervised/session.blood)
   compares the *latest* initial observation to the *earliest* final
   observation. A 320,000-tick minimum targets 20 ms. A gap above
   128,000 ticks restarts the candidate; a read wider than 512 fails.
   Time spent in transmission does not establish a button edge.
3. Requalify before permitting another transfer and **again after
   RAM fill**. Refuse a changed watchdog profile or a delay of at least
   160,000 fast or 2,048 LP ticks since authorization. Only a completed
   turn with a confirmed frame count can request RTC service.
4. Stop after the normal OFF, 128 turns or 2,560,000 fast ticks of
   polling (160 ms at the assumed rate). This is a synthetic exercise,
   **not a human button window**. Refuse a new ON without 21 subsequent
   samples available and more than 640,000 fast ticks left. A controlled
   timeout while lit may request one OFF if still authorized. No service
   on a terminal turn. Suppress service in the final 16,000 fast ticks
   and recheck time after progress. These are observation bounds, not
   proof of physical MMIO latency. No subsequent ON or blind retry on a fault.

Codes 27–29 mean lost wiring, invalid button sample or application
timeout respectively. Codes from each guard propagate; 25 reports
unconfirmed disable. Disabling an enable latch does not clear a lit
pixel. On a clock, permission or TX failure, the light may remain on.

## Reproduce offline

Use the [supervised tools](supervised.md#build-and-replay) and a fresh output name:

```sh
python3 tooling/build-supervised.py "$BE" --probe session --name supervised-session
python3 tests/supervised_session.py .local/supervised-session/supervised.elf
```

[Whole-program tests](../../tests/supervised_session.py) check each
bus access until a real park. The ordinary transcript has 8,943
accesses, three RTC requests and frames off → `0c0401 / 01040c` → off.
Fourteen normal outcomes and 40 refusal or timeout traces cover both
wraps, grant cutoffs, held BOOT, bounce, a one-tick-short window,
gap boundaries, final eligible turn, timeout recovery and subsequent
clock, gate, lock and transfer failures. All clocks and replies are
synthetic. The [responsive timing sweep](pacing.md) is a different test.

Two builds matched; REA confirmed RV32 little-endian. ELF SHA-256:
`c8dd6363eb19e873a8385e0bd71d7030bb755870ca556ea12859c5eabba95816`.
There are 9,998 bytes of RX including alignment; the 16 KiB stack is
NOLOAD. Neither number is a language percentage or the size of an ESP
image. The [SDK replay](sdk-session.md) checks the framed image and
performs the transfer without a simulated host jump. The [hardware review](boot-review.md) remains binding.
