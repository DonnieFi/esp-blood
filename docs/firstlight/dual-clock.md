# First Light · bounded two-clock startup

This [Blood probe](../../firmware/supervised/clock.blood) starts after
the [interrupt checks](supervised.md). It deliberately does **not**
alter PLL, select a new oscillator, reset a peripheral, reprogram a
counter, service a watchdog or touch GPIO.

## Supported handoff

The polling application must have exclusive use of both snapshot latches,
no request in flight, and independently safe, bounded MMIO. Check PMU,
PCR, slow-clock enables, reset bits, redundant 40 MHz crystal metadata,
alarm enables and pending status twice. Accept only SYSTIMER's documented
default `0x46000000` or the already enabled `0xc6000000` profile. The
only configuration change permitted is setting register-clock bit 31
on the default profile. Recheck all gates and the result before sampling.
A read of zero on a write-trigger field cannot prove an idle engine.

The [52-bit counter](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/systimer_reg.h)
must clear VALID, complete a fresh request in 64 polls, repeat both halves,
retain VALID and clear again. The independent [48-bit LP counter](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/lp_timer_reg.h)
has no VALID bit. Strobe bit 28 and repeat both halves in buffer zero.
The loaded program never infers time from a single low word.

Require at least 32,000 fast ticks in at most 2,048 additional samples.
Reject 256 consecutive repeats, a fast step over 1,600,000 ticks or a
qualification span over 160,000 ticks. The two LP captures bracketing
each endpoint must span at most eight LP ticks. Even at the two extreme
possible elapsed intervals, require 88–160 fast ticks per LP tick.

These are **test policy bounds**, not chip tolerances. The nominal
16 MHz and RC_SLOW 136 kHz profile gives about 118 fast ticks per slow
tick. Two clocks can drift together. The LP timer and RTC watchdog share
a timebase; the sample does not establish elapsed watchdog time, oscillator
accuracy or a power-on epoch.

## Replay

Use [the same tools](supervised.md#build-and-replay) and Node.js 24+ with
`@anomaly/tear` 0.4.0 installed globally.

```sh
python3 tooling/build-supervised.py "$BE" --probe clock --name supervised-clock
elf=.local/supervised-clock/supervised.elf
python3 tests/supervised_clock.py "$elf"
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
PBT_SEED=56321 node --test tests/dual_clock.tear.test.mjs
```

[The transcript test](../../tests/supervised_clock.py) passes nine
positive cases and 329 refusals, each requiring a particular park code
and no extra bus access. These include low and full-width wraps, two
clock profiles, dropped configuration, stale and torn values, activity
during revalidation, timeout and rate disagreement. The [property](../../tests/dual_clock.tear.test.mjs)
accepts a boundary and rejects the adjacent tick with both counters
crossing wrap. It caught two disposable source mutations: an upper bound
of 161 and the wrong endpoint of the first LP bracket. Input 32767
replayed the second failure, passed against the original program and
is retained as a fixed example. Set `FIRSTLIGHT_CLOCK_ELF` to select
another fresh clock probe.

Two builds matched; REA checked the little-endian RV32 ELF.
SHA-256: `57d5ea50472da7b80756772ff863e1c80c0d61c89d2a3cb7285cf484b7ff893a`.
All timing and register inputs are simulated. [No physical trial](boot-review.md).
