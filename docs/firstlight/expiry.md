# First Light · what can survive a failed boot?

**Simulation only. No installation approval.** A quiet CPU is not
evidence that an external LED is off. A reset banner is not evidence
of a full time allowance. These experiments use the same
[unmodified C6 rev0 ROM reference](rom.md) and [unchanged LED app](owned.md)
as the prior direct control. There is no SDK stage or host jump to
the app. No live device, flash image file, radio or OpenClaw node.

## Reproduce the full experiment

Use the [standalone tool versions](README.md#reproduce-it), esptool
5.7.0, Node.js 24+, `@anomaly/tear` 0.4.0 and the
[matching local ROM ELF](rom.md). Use a fresh lowercase alphanumeric
tag. No attached board, prior capture or application secrets are needed.

```sh
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
bash tooling/check-expiry.sh restart1 "$BE" "$ROM_ELF"
```

This builds the owned LED control twice, compares the build artifacts
and runs the original isolated LED and counter cases plus all checks
below. The [Tear property](../../tests/expiry.tear.test.mjs) also
starts the compiled app directly with generated stack patterns,
irrelevant cause bits, other reset words and adverse RTC inputs. It
checks the exact read-only prefix for an ineligible reset, a nonzero
write-gate sample, flashboot and active RTC configurations. It is
not a randomized ROM or physical watchdog model.

## What code 34 means

With the [pinned tools](README.md#reproduce-it), local ROM ELF and a fresh tag:

```sh
python3 -B tooling/direct.py owned stop1 --build "$BE" --check
app=.local/supervised-owned-stop1/supervised.elf
python3 -B tests/rom_causes.py "$ROM_ELF" "$app"
```

Two clean builds matched each other and the prior
[11,278-byte executable ledger](direct-owned.json) exactly; independent
REA inspection agreed on RV32 LE and the ELF digest. **No firmware
changes.** The ROM loads and rereads 11,280 bytes including two zeros.
These are the low five bits of the
[ESP-IDF v5.5.7 reset reason](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/include/soc/reset_reasons.h).
Each pair supplies the same reason with bit 5 (core reset flag) clear
and set. The ROM banner within each pair is identical.

| Reason | Steps, flag 0 / 1 | App reads, flag 0 / 1 | Last app read, flag 0 / 1 |
| --- | ---: | ---: | --- |
| 0x01 POWERON | 121,667 / 121,637 | 24 / 20 | RTC CONFIG0 / reset cause |
| 0x09 LP_WDT_HPSYS | 122,949 / 122,949 | 20 / 20 | reset cause / reset cause |
| 0x0d LP_WDT_CPU | 122,423 / 122,423 | 20 / 20 | reset cause / reset cause |
| 0x10 LP_WDT_SYS | 122,806 / 122,806 | 20 / 20 | reset cause / reset cause |

The [16 runs](../../tests/rom_causes.py) use two initial SRAM fills.
Each starts at the ROM vector, holds the supplied cause constant and
checks the entire instruction-address sequence, ROM bus and flash copy,
handoff, app trace and return. Steps count observed instruction hooks
through the return at `0x408000d0`; the earlier stop hook at
`0x40800028` preempts that recorder. Not cycles, seconds or bounds.

All 16 reached refusal **34** with 104 observed stack bytes in the app
and **no app peripheral writes**. Only unflagged reason 1 reached the
RTC check. The other seven inputs stopped earlier. The model leaves RTC
CONFIG0 at `0x13214`, hold at 200,000 and both group watchdog words at
`0x4c000`. This is not evidence of the counter's remaining time or
even that it is advancing. The [physical gate](boot-review.md) stays closed.

## How much lifetime was available?

**Unknown.** The fixed register values above do not supply a lower
bound. A [second test](../../tests/rom_expiry.py) applies an instruction
allowance that the firmware cannot read. It does not emulate a watchdog
countdown, predict its rate or assert a reset.

```sh
python3 -B tests/rom_expiry.py "$ROM_ELF" "$app"
```

For unflagged reason 1 on each SRAM fill, take a reference through
refusal and a control without an instruction cutoff (both have host
timeouts). Repeat just before, at and after 11 observation points:
two ROM polling sites, first payload load, first and last copied word,
ROM call, entry, first application load, RTC CONFIG0 load, return and
arrival at park. The overlapping neighborhoods produce **29 distinct
allowances per fill**. Check each exact instruction-address prefix,
integer register file, selected CSRs, full SRAM digest, peripheral
history, ordered flash events and completed app reads.

| Observed step allowance | Difference at that boundary |
| ---: | --- |
| 55,030 → 55,031 | No copied bytes → first word copied |
| 86,039 → 86,040 | 11,276 → 11,280 copied; no reread yet |
| 121,395 → 121,396 | ROM call → first app address; all 11,280 reread |
| 121,644 → 121,645 | 23 → 24 app reads; RTC CONFIG0 now sampled |
| 121,667 → 121,668 | PC already at park → stop hook observes result 34 |

The last two have the same recorded PC list. Neither establishes
execution of the park loop. There were no app **peripheral** writes;
stack memory was used.

Separately, the two flag variants of cause 9 were stopped before and
after their twentieth load on both fills. The PC sequences match,
yet register `a0` changes from the reset-register address to 9 or 41.
Swapping those expectations must fail. This checks the data loaded
by compiled code, not just the fixture dictionary.

## Re-entry with retained SRAM

```sh
python3 -B tests/rom_retry.py "$ROM_ELF" "$app"
```

The [re-entry test](../../tests/rom_retry.py) makes two things explicit:
the host supplies each new reset vector, and the next CPU receives the
**entire 512 KiB SRAM snapshot** from its predecessor. The second
instance starts with a contrasting fill, which the test replaces and
checks byte for byte before its first instruction. Registers and
peripherals use fresh model inputs, including system RTC watchdog
reason 16. A cutoff does not generate that reason. No bootloader,
flash contents or reset circuitry is changed.

For each of the two fills, eleven snapshots span the early polls,
empty, four-byte, all-but-one-word and complete copies, ROM transfer,
the last RTC load and arrival at park. On all 22 second attempts, ROM
recopied and reread all 11,280 bytes. The test checks inactive regions
outside the low payload, observed stack and upper ROM workspace. The
second CPU's PC sequence and loader events must match the corresponding
fresh system-reset control; the app refuses at the reset cause after
20 reads. It does not emit an LED frame.

Two extra runs start with stale first, middle and final SRAM bytes.
The ROM replaced all three from the unchanged simulated flash source.
This **does not** test recovery from damaged flash. Then three
consecutive system-reset trials per fill are cut immediately before
the application's return, each carrying the preceding SRAM. Removing
the cutoff on a fourth trial leads to the same refusal 34. None of
these observations establishes a spontaneous restart, physical SRAM
retention, an attempt limit or an operational recovery path.

## Does refusal turn off a previously lit LED?

**No clear is requested on these restart paths.** Whether the LEDs
actually remain lit depends on external power, pin behavior, frame
delivery and the reset. We did not measure any of those.

```sh
python3 -B tests/rom_latched.py "$ROM_ELF" "$app"
```

The [two-run experiment](../../tests/rom_latched.py) first uses the
[conditional LED fixture](owned.md#countdown-and-restart-limits) with
an initially inactive RTC watchdog. Its independent decoder observes
the words at each TX start, **not physical delivery**. It then starts
a separate CPU from the original ROM, carrying only the prior image's
exact mapped code and stack bytes, filling other SRAM with a known
pattern. The second CPU has freshly modeled RTC inputs, including a
closed write gate and CONFIG0 `0x13214`. Even the interrupted service
case does **not** prove a reset relocks an open gate.

| First run | Decoded commands | Modeled GPIO8 enable supplied at restart |
| --- | --- | --- |
| Short initial count | clear | 1 |
| Later cutoff | clear, colour | 1 |
| Interrupted third service, gate open | clear, colour | 1 |
| Uninterrupted control | clear, colour, clear | 0 |

Two fills × four histories × six watchdog cause/flag combinations
give **48 restarts**. Of these, 24 followed a colour command. Each
reloaded application refused at 34 after 20 peripheral reads and no
peripheral writes. The 320 bytes between the old 424-byte stack depth
and the new 104-byte depth compared equal. A second set of **24**
colour-history runs supplied GPIO8 enable zero instead. The same PC
paths and app refusals occurred, but the GPIO enable values differed.

ROM **does** access whole GPIO control registers. The model checks
every transaction against a same-cause control, including the order,
issuing PCs and values of two read/modify/write pairs for
`GPIO_ENABLE` and eight for `LP_AON_GPIO_HOLD0`. The simulated ROM
preserved bits 8 and 9 as **supplied**. Four extra system-cause runs
use both bits or all bits set as sensitivity controls, not expected
boot states. No modeled restart issued a new RMT command. Eight
synthetic writes separately challenge the observer.

Under an external hold-last-frame assumption, there is no replacement
command for a prior colour. This does not model continued transmission
by a peripheral, pad routing or residual electrical activity. **Do not
rely on a reset, a clean boot log or a software refusal to force dark.**
