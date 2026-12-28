# First Light · inherited-state report

**Offline only. A report is not a grant.** This separate [Blood probe](../../firmware/supervised/probes/inherited.blood)
asks what can be learned without taking any peripheral ownership. On every
return, including a match, the CPU parks. No LED, radio, console, mailbox,
counter capture, watchdog unlock or feed. It does set up its CPU trap
vector, mask interrupts, and use its own stack.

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
