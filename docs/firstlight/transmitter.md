# First Light · crystal-clocked transmitter

**RV32 simulation, not an installation image.** This strict control
deliberately rejects ambiguous completion samples. It refused **25 of
40 nominal dark frames** in a polling-phase sweep. This is a failure
of the *sampling schedule*, not a measured defect rate or an LED
measurement. The [paced path](pacing.md) addresses this schedule.

## Setup and readback

[Blood](../../firmware/supervised/driver.blood) follows [clock qualification](dual-clock.md)
and [pin ownership](ownership.md). With both output enables off, gate
the PCR group clock, select XTAL and enable again. The
[v5.5.7 HAL](https://github.com/espressif/esp-idf/blob/v5.5.7/components/hal/esp32c6/include/hal/rmt_ll.h#L141-L208)
encodes integral 1, denominator 1 and numerator 0 as NUM=0, B=1, A=0.
The enabled PCR word is `0x700040`. The group does not depend on a
running PLL for the new rate. A real 40 MHz crystal is still an assumption.
Dividing by four in TX0 would give 100 ns per tick.

Use direct memory access, two 48-word blocks, no carrier or wrap and low
idle. Check persistent writes immediately. Strobes come from constants,
never read/modify/write of a command register. Check the active route
and pin contract again before enabling **only** GPIO8. Check it again
before each transfer and after acknowledgment.

## Frame and fault contract

- Reset both pointers. Write and compare all 96 words: two 24-bit
  MSB-first GRB values, 280 µs low latch, terminator and zero tail.
  Word 48 crosses the first block. Require idle, no RAM errors and
  read offset zero. Wait at least 4,480 SYSTIMER ticks for low idle.
- Separate UPDATE and START. Check configuration after UPDATE, again
  before START and immediately after START. Readback cannot prove
  shadow-to-active transfer or actual clock rate.
- Require a fresh busy sample, END without any other raw event, idle
  status and a cleared END after W1C. Refuse a memory fault or
  simultaneous error even when END is set. Limit both low and transmit
  waits to 256 iterations each and 16,000 ticks. Time is sampled
  around each poll; the strict version requires the **lower bound**
  to reach 5,402 ticks for dark or 5,415 for the test colours.
- On exit request GPIO8 disable first if accessible. When a transfer
  failed, request STOP then STOP+UPDATE only if gates and configuration
  still agree. No retry, no recovery illumination. This does **not**
  prove that the transmitter stopped or clear already latched pixels.
- Park 21 setup, 22 pre-start, 23 guard time, 24 uncertain transfer,
  25 unconfirmed disconnection, 26 in-flight clock failure. A park
  code of zero means three simulated transfers and an observed
  disabled enable latch. No physical watchdog grant is made.

## Reproduce the evidence

With the [supervised tools](supervised.md#build-and-replay), use a fresh name:

```sh
python3 tooling/build-supervised.py "$BE" --probe tx --name supervised-tx
elf=.local/supervised-tx/supervised.elf
python3 tests/supervised_tx.py "$elf"
python3 tests/tx_strict.py "$elf"
```

[The receiver](../../tests/supervised_tx.py) decodes the actual MMIO writes
at each START. It reconstructed off → `0c0401 / 01040c` → off, 337.6 /
338.4 / 337.6 µs **calculated** with the modeled tick. The scripted
suite matched six success and 227 refusal traces, including corrupted
readbacks at every RAM location, deadline boundaries, clock rollover,
stuck flags, gate loss and lost disables. The [separate sweep](../../tests/tx_strict.py)
varies ten polling periods and four phases. A valid END can arrive
between the previous clock sample and the raw read while the lower
bound still says "too early". The control refuses it.

At commit `797b841`, two clean builds matched and REA confirmed little-endian
RV32. See [pacing](pacing.md) for the current strict build. Original ELF SHA-256:
`fc8eb6bc7941bc819afbe439adf39b50eba83c2f8000ee20dc6c5a4cdfac53e1`.
No waveform, latency or recovery on silicon is established. See the
[physical gate](boot-review.md).
