# First Light · arrival diagnostic

A [Blood entry point](../../firmware/supervised/probes/arrival.blood)
that **only observes** the inherited supervised profile. It does not obtain a
watchdog allowance or touch the LEDs. This is an SRAM simulation. It neither
replaces the existing bootloader nor starts at the chip's ROM reset vector.

## Reproduce

Use the [standalone tools](README.md#reproduce-it) with a fresh tag:

```sh
python3 tooling/direct.py arrival a1 --build "$BE" --check
python3 tests/direct_arrival.py .local/supervised-arrival-a1/supervised.elf
```

[The builder](../../tooling/direct.py) uses the same audited reset, trap
and MMIO boundary as [supervised First Light](supervised.md) and a distinct
Blood root. The [ledger](direct-arrival.json) replays the link. Two clean
builds matched. REA identified little-endian RV32. The 1,294 executable
bytes contain 1,194 from Blood roots, 28 glue, 52 inline assembly and 20
alignment; no C runtime, vendor or unassigned bytes. The shared volatile
write primitive is linked but not invoked. The program sets CPU state
and writes its own stack; **no peripheral writes** does not mean no stores.

## Interpretation

- Reuse the [watchdog checks](watchdog.md) twice, including disabled CPU
  interrupts, active SYSTIMER, the power-on reset cause with the core reset
  flag clear, watchdog profile and both timer groups. An inactive SYSTIMER
  fails here; no attempt to start it. Require the same watchdog divisor.
- After each sweep check both high bits of LP_TIMER interrupt RAW and ENA
  for HP and LP (offsets 0x28, 0x30, 0x38 and 0x40 in
  [IDF v5.5.7](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/lp_timer_reg.h)).
  These are not the alarm-enable triggers. There is no counter snapshot.
- Return to a terminal park: 16 or 31 for watchdog/profile refusal, 30 or
  32 for LP interrupt conflict, **33 for a match, never a time grant**.
  The [RV32 test](../../tests/direct_arrival.py) checks the entire bus
  transcript, disallows SRAM data outside the stack and rejects use of
  uninitialized stack bytes. Four matches each took 96 register reads;
  922 refusal runs include individual bit changes in both sweeps, all
  four divisors against one another, reset flags and inconsistent holds.

Two good snapshots cannot prove time remaining, clock rate, reset history,
exclusive use or the absence of a reset loop. The model assumes accessible,
bounded reads. A device can hang on an inaccessible register or reset in
park. This diagnostic is **not** a replacement for the simulator's grant.
The [hardware decision](boot-review.md) remains NO-GO.
