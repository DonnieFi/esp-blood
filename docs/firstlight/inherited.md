# First Light · inherited-state report

**Offline only. A report is not a grant.** This separate [Blood probe](../../firmware/supervised/probes/inherited.blood)
asks what can be learned without taking any peripheral ownership. On every
return, including a match, the CPU parks. No LED, radio, console, mailbox,
counter capture, watchdog unlock or feed. It does set up its CPU trap
vector, mask interrupts, and use its own stack.

## Reproduce the complete experiment

With the [standalone tools](README.md#reproduce-it), Node.js 24+,
`@anomaly/tear` 0.4.0, esptool 5.7.0, a fresh alphanumeric tag, and
the [local C6 rev0 ROM reference](rom.md):

```sh
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
bash tooling/check-inherited.sh cold1 "$BE" "$ROM_ELF"
```

The command builds twice, compares both ELFs and ledgers, runs all three
CPU checks below and exercises [a Tear property](../../tests/inherited.tear.test.mjs)
against the compiled program. The property combines two selectors and
unrelated bit patterns, then introduces a hazard at one of 47 masked
read positions in either survey. Both the report and exact prefix must
match. REA inspection of the linked image independently identified
little-endian RV32 and the ledger's ELF SHA-256.

## Two ordered, passive surveys

After the shared entry prefix, the program stops on the first mismatch.
Only a match triggers a second sweep. Two sweeps compare **classifications**
and the delay selector, not every bit of two snapshots. Values can change
between reads, or twice between observations. The class number is in the
return register at park, observed by the emulator, not printed on a board.

| First result | Observed mismatch or report |
|---:|---|
| 40 | CPU state, PLIC or interrupt matrix not quiet |
| 41 | Shared clock gates, source, crystal record, interrupt or snapshot checks |
| 42 | SYSTIMER configuration not the modeled cold word `0x46000000` |
| 43 | LP clocks, reset cause or watchdog delay-selector error flags |
| 44 | RTC protection readback, configuration `0x13214` or stage-zero hold `200000` |
| 45 | Super watchdog fields (width 300, reset flag clear, no auto-feed, not disabled) or protection readback |
| 46 | LP watchdog or LP timer raw/enable flags |
| 47 | Timer group APB or function gate bits |
| 48 / 50 | TG0 / TG1 PCR gate, reset, WDT source/enable or register-clock fields |
| 49 / 51 | TG0 / TG1 watchdog configuration not `0x4c000`, or WDT raw/enable flags |
| 52 | Second survey refused or the selector changed |
| 60–63 | Both surveys matched with selector 0–3; **park only** |

The reset filter requires cause 1 **and** a clear CORE0_RESET_FLAG. ESP-IDF
v5.5.7 `lp_clkrst_reg.h` gives bit 5 a default of one: a returned low
six bits of `0x21` refuse at 43. A bare cause of 1 is a test input,
not a promise about a power-on reset.

The modeled flashboot bits stay set. The probe does not require or
claim that any watchdog is inactive. It cannot observe current countdown,
elapsed ticks, the physical source rate, successful reload or reset behavior.
The PCR source field selects XTAL in this fixture; that alone does
not reconcile the separate CONFIG0 bit 21 clock description in
`timer_group_reg.h` or establish a frequency. The two protection words are readbacks, not a proof of write protection.

**Even a passive load might not return.** See ESP-IDF v5.5.7,
`components/soc/esp32c6/register/soc/timer_group_reg.h`, `TIMG_REGCLK_REG`.
Bit 31 defaults to zero; the description says registers cannot then be
read or written. We do not assume the clock register itself is exempt.
A *returned* `0x70000000` refuses before reading that group's watchdog;
`0xf0000000` is only a conditional fixture, never a write. A missing
response is not a refusal or a bounded hardware path.

## Repeat the standalone diagnostic

Use the [pinned tools](direct.md), an unused alphanumeric tag and a
clean output directory per run. `BE` points at the pinned blood-esp checkout.

```sh
python3 -B tooling/direct.py inherited ia --build "$BE" --check
python3 -B tooling/direct.py inherited ib --build "$BE" --check
cmp .local/supervised-inherited-ia/supervised.elf .local/supervised-inherited-ib/supervised.elf
python3 -B tests/direct_inherited.py .local/supervised-inherited-ia/supervised.elf
```

[Executable ledger](direct-inherited.json): 1,294 bytes, of which 1,194
are attributed to Blood roots, 28 to glue, 52 to assembly and 20 to
alignment. No linked C runtime, vendor archive or unattributed bytes.
That is **not** a claim about the chip ROM. The shared glue still exports
a four-byte write primitive. Its definition is present, with no object
relocations or named call targets to it. All 42 read call sites remain.
The runtime transcript independently rejects writes.

The [RV32 test](../../tests/direct_inherited.py) covers 1,099 reports
including the four-by-four delay selector grid, first- and second-sweep
bit faults on the listed fields, all 63 other reset causes and both
closed register gates. A full survey is 48 ordered reads. Deepest
observed stack use is 48 bytes, not a worst-case bound. The early trap
and bad-vector controls run separately.

## From the reset vector

Use the [pinned local rev0 ROM reference](rom.md), not a device dump:

```sh
python3 -B tests/rom_inherited.py "$ROM_ELF" .local/supervised-inherited-ia/supervised.elf
```

[One RV32 core](../../tests/rom_inherited.py) runs the original ROM,
selects flash, reads an in-memory envelope, copies and rereads 1,296
bytes including two pad bytes, and executes its own jump. No new CPU,
register edits at transfer, direct PC assignment, ROM patch or SDK stage.
The original [loader checks](../../tests/rom_load.py) still bind the
console bytes, registers, 351 data reads from simulated flash and 3,260
ordered loader events. The report runs with both 0xa5 and 0x5a SRAM fills.

**Measured in this model, not on a chip:** both reset words `1` and
`0x21` produce the same `rst:0x1 (POWERON)` console line. We supply
the chosen word from the first reset read, pin each main bus trace,
and keep it unchanged into Blood. The banner alone cannot choose
between the first two rows below.

| External inputs | Result at park |
|---|---:|
| Reset flag set, cause 1 | 43 |
| Flag clear, both group clock registers return the closed value | 48 |
| Flag clear, only group 0 returns the open value | 50 |
| Flag clear, both return the open value, delay selector 0 | 60 |
| Any of seven separate second-pass changes with both groups readable | 52 |

The remaining inputs are deliberately favorable. The ROM model already
supplies some values (including watchdog words and timer samples).
Seventeen additional register values are supplied **only** for gaps at
transfer: SWD protection, six IRQ words, four PCR words, two gate words
and four group interrupt words. None replaces a value the model already
has. None of this establishes what the physical ROM or peripherals leave.

Per fill: four fixed reports, seven drift reports and two observation
cuts. The changes concern the reset flag, hold, SWD width, LP watchdog
raw interrupt, delay selector, first group gate and last group raw
interrupt. A changed legal selector is not an error until both surveys
finish. The two cuts stop **before** the respective register load, with
no report. They locate a dependency, not an emulated timeout. No
application peripheral writes on any of the 26 paths.

## What the CPU cannot tell us

```sh
python3 -B tests/inherited_faults.py "$ROM_ELF" .local/supervised-inherited-ia/supervised.elf
```

The [independent controls](../../tests/inherited_faults.py) exercise both
passes. There are 20 CPU changes (global interrupt enable, three individual
machine enables, two trap vectors, a writable pending bit and three modeled
machine pending signals). They stop at 40 or 52. The three machine signals
are supplied at the output of the actual pending CSR read because Unicorn
ignores attempts to set those inputs. The remaining 64 controls distinguish
zero register-clock reads from changes outside the selector mask. All check
for a complete report and no host timeout.

Starting from the ROM vector, the fully readable model observed 70,679
instructions before the first visit to park. We separately varied:

- the remaining *synthetic instruction allowance* at that point (one or
  100,000 units),
- values not sampled by the program: three later RTC holds and both timer
  group prescalers and first holds (nominal fixture words versus zeros).

All four combinations produced identical instruction addresses, read counts
and report 60 per fill. This survey does not inspect those hidden words
or the group watchdog write keys. The unsampled values are alternative
input data, **not** simulations of their effects on the hardware.

Seven shorter allowances per fill stopped at exact prefixes of the same
trace: first payload word, loader call, app entry, first load of each
survey, final load, and the instruction before park. Even after all 96
loads, the last cut had no reported result. No clocks, deadlines in
seconds or resets are inferred. These are observation cuts, not firmware
exits and not a watchdog simulator. Five additional synthetic observer
challenges after each completed run check that a peripheral write, ROM
execution or data read, and out-of-stack or uninitialized reads all
reject for the intended reasons. They are not injected CPU instructions.
