# First Light · arrival diagnostic

A [Blood entry point](../../firmware/supervised/probes/arrival.blood)
that **only observes** the inherited supervised profile. It does not obtain a
watchdog allowance or touch the LEDs. This is an SRAM simulation. It neither
replaces the existing bootloader nor starts at the chip's ROM reset vector.

## Run both experiments

Use the pinned [standalone dependencies](README.md#reproduce-it),
esptool 5.7.0, Node.js 24+ and `@anomaly/tear` 0.4.0 (global or set
`TEAR_ROOT` to its package directory). From the repository root:

```sh
bash tooling/check-direct.sh first1 "$BE"
```

[This command](../../tooling/check-direct.sh) requires a fresh lower-case
alphanumeric tag and no saved SDK artifacts. It checks the read-only probe
below and the [conditional startup and LED session](owned.md), both byte
ledgers, counter controls and the capsule-size property. A passing run
means the modeled results reproduced. It does **not** grant hardware
approval. Here “direct” means one host-modeled SRAM load followed by one
entry. It is **not** Espressif's alternate Direct Boot mode.

## Reproduce the diagnostic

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

## Direct SRAM envelope

This is a different experiment from the [factory app frame](image.md).
The [in-memory fixture](../../tests/direct_capsule.py) uses esptool 5.7.0
to pack a single executable load. It has no second SDK stage, partition
search, mapped payloads, stack bytes, app descriptor or mailbox. Blood
takes the role of the first mutable code **in this model**. There is no
flash reader in that program. A host supplies the ROM loading effect;
it does not run the chip's mask ROM or validate a secure boot chain.

```sh
python3 tests/direct_entry.py .local/supervised-arrival-a1/supervised.elf
# With Node.js 24+ and @anomaly/tear 0.4.0:
TEAR_ROOT="$(npm root -g)/@anomaly/tear" node --test tests/ram.tear.test.mjs
```

- The entry is 0x40800000. Load 1,294 executable bytes plus two word
  padding bytes. Leave the stack range 0x4080c000–0x4080ffff dirty.
  This stays below the high SRAM uses in the
  [C6 SDK link description](https://github.com/espressif/esp-idf/blob/v5.5.7/components/bootloader/subproject/main/ld/esp32c6/bootloader.ld).
  The 32 KiB frame cap is a test policy, not a statement about the ROM.
- esptool round-trips the bytes. A [separate reader](../../tests/ram_format.py)
  checks entry, metadata, single load, sizes, tail, checksum and digest,
  then requires byte identity to text from a separately pinned ELF.
  The last check is the host's, not authentication by the firmware.
  The 1,376-byte frame hashes to
  `d598a7b9ebb8ac63f5c2e44ca148035c5a8bb63893d28020962c29a456c374b3`.
- [Checks](../../tests/direct_entry.py) reject all 11,008 individual bit
  changes, all 1,376 strict prefixes, three extensions and seven changes
  with recomputed public check fields. Tear varies synthetic text lengths,
  padding and bytes separately. No serialized image is saved.
- Only the selected segment bytes populate simulated instruction memory.
  Four profiles reach report 33; a cold inactive SYSTIMER, initial
  interrupt and late LP conflict stop at 16, 16 and 32. All begin at the
  packed entry. RX and RW permissions, cycle progress, SRAM access and
  ROM handoff are assumptions. This shows **neither** hardware boot
  **nor** permission to replace the installed loader.
