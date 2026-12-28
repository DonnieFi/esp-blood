# First Light · RTC age at the SDK handoff

**Simulation only. No installation.** This [separate Blood diagnostic](../../firmware/supervised/probes/witness.blood)
does not take the pins, start a system timer, feed a watchdog, read a
mailbox or even print a marker. Its only possible peripheral writes are
two RTC snapshot requests. Every outcome stops in a loop. The observer
reads the return register, not a device console.

## What time can the application know?

The [unchanged C6 ROM and SDK](rom.md) ran on the same simulated CPU
as this program. The SDK calls the ROM to set the stage-0 hold
(`0x40020e0c`), request a feed (`0x40020efa`), enable the RTC watchdog
(`0x40020f00`) and relock it (`0x40020ee0`). **Only then** does the
loader take eight snapshots at `0x4086ef22`, via its random-byte routine.
Even a perfect copy of the last one omits time spent before it.

The [ESP32-C6 TRM v1.2](https://documentation.espressif.com/esp32-c6_technical_reference_manual_en.pdf)
§12.4.3 describes the 48-bit RTC timer, which continues through sleep
and resets other than power-up. Each trigger moves BUF0 into BUF1.
§15.2.2 describes the shared slow clock and the stage-0 period:

    P = hold << (delay_selector + 1) = 1,224,000 source ticks
    U = absolute RTC count at the last application capture
    P - U >= 57,344  iff  U <= 1,166,656

The threshold comes from the [session's runway check](../../firmware/supervised/session.blood).
If the active stage lasts at least P ticks, started no earlier than the
timer origin, and U is current, continuous, unwrapped and never behind
the watchdog, then elapsed stage ticks are at most U. That gives a lower
bound **at capture**, not seconds or a promise about the next instruction.
Static configuration, clear flags and two matching reads cannot establish
these premises. Timer-group watchdogs are **not** qualified here. The SDK
trace still leaves TG1 bit 14 set. §15.2.2.4 names MWDT0 and RWDT for
automatic flash protection; a set bit alone is not evidence of a running
MWDT1. The existing application guard is unchanged.

## How it fails

Three CPU, clock and watchdog profile checks surround two UPDATEs.
Require a nonzero strictly increasing pair, zero high words, consistent
repeat reads and exact rotation. Leave at least one tick for each
remaining update. A slow but valid device can be rejected. Codes 80–84
are initial CPU, clock, reset/selector inputs, watchdog and interrupt
refusals, respectively; 85 is a bad pair, 86 insufficient room, and
87 a failed profile recheck. Codes 96–99 identify a conditional match
for selector 0–3. **None authorizes service or output.**

[Ten cases per RAM fill](../../tests/rom_witness.py) use the original
loader instructions with synthetic clocks, memory, entropy, peripherals
and a read-only factory window. Both fills produced the same outcomes.
The SDK made two passes of 388 word stores each. The test checks the
whole copied segment, gap, stack, untouched mailbox area, SDK jump,
application accesses and 64 completed terminal jumps.

| Input | Report | Observation |
|---|---:|---|
| Ordinary | 96 | Two UPDATEs, no other application writes |
| At limit / one tick later in the captured value | 96 / 86 | Subtracting the last SDK sample would wrongly admit the latter |
| Already too old / overflow flag present | 86 / 84 | No application UPDATE |
| Second trigger ignored | 85 | BUF1 did not rotate |
| At limit, one tick passes before readback | 96 | Only 57,343 ticks left in the shadow model |
| Same visible limit, capture lags by 57,343 ticks | 96 | Only one modeled tick left |
| Hold synchronized / old hold still active | 96 / 96 | At tick 390,000 the modeled margins are 834,000 / 10,000 |

The last three comparisons pin identical SDK trace, application bus
transcript, return and final stack against their controls. They vary
unobserved timing or effective hold, **not** the visible register words.
These are counterexamples under explicit fault assumptions, not evidence
that silicon exhibits those faults or that a reset was delivered.

## Reproduce

Use the [reference ROM and SDK inputs](rom.md#repeat-the-offline-suite)
and the [standalone toolchain](standalone.md#reproduce). Use a fresh
lowercase alphanumeric tag. No device or board backup is an input.

```sh
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
bash tooling/check-witness.sh ready "$BE" "$ROM_ELF" "$IDF_BUILD"
```

The [byte ledger](witness.json) accounts for 1,550 RX bytes: 1,246 Blood
root, 28 glue, 52 explicit assembly, 224 alignment, zero C runtime,
vendor or unknown. REA 7.1.0 independently matched the file identity and
little-endian RV32 format. This excludes ROM and the separate SDK.
The ephemeral 65,648-byte image holds 1,552 SRAM bytes including padding.

The [isolated CPU checks](../../tests/rtc_witness.py) cover all four
divisors, every ordered selector change and 1,332 profile plus 792
snapshot single-bit faults on the selector-zero trace. [Tear](../../tests/rtc_witness.tear.test.mjs)
varies both gaps and the divisor, with three fresh CPUs per case.
The full reset replay uses selector zero only. It also rebuilds the
old supervised session and requires its original missing-grant refusal.
The [hardware decision](boot-review.md) stays **NO-GO**.
