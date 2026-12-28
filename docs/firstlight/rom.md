# First Light · C6 rev0 ROM reference

**Offline compatibility tests, not a board boot.** These experiments take
Espressif's own unmodified `esp32c6_rev0_rom.elf` as a local input. The
file is not part of the repository, an application dependency or a ROM
readback of a specific device. Use the [standalone tools](README.md#reproduce-it)
plus esptool 5.7.0. We checked the same SHA-256 in two installations of
`esp-rom-elfs` (20241011 and 20260528):

```text
788e1d38724aeb8fd974fa10c4a7b089c02627d35342ce84b9e0b12b239f3551
```

[Map only the pinned regions](../../tests/c6_rom.py): the 270,742-byte
executable load at 0x40000000 and the 24,488-byte constant region at
0x40048400. Both are read-only, with execute permission only on the
former. Do not treat the extra flash segment or zero-fill RAM as mask
ROM. All executable bytes here are **vendor ROM**, beyond
[the app ledger](direct-owned.json). No source-language split of ROM is
inferred. REA independently identified the reference as little-endian RV32.

## Watchdog comparison

Use the [saved IDF build](sdk-load.md) and both direct probe ELFs:

```sh
python3 tooling/direct.py arrival rom1 --build "$BE" --check
python3 tooling/direct.py owned rom1 --build "$BE" --check
python3 tests/rom_watch.py "$IDF_BUILD" "$ROM_ELF" \
  .local/supervised-arrival-rom1/supervised.elf \
  .local/supervised-owned-rom1/supervised.elf
```

The [older SDK check](watchdog.md#check-the-loader-request) recorded
calls. [This runner](../../tests/rom_watch.py) executes the SDK's
`bootloader_config_wdt` and **the ROM implementations** of those calls
in a single RV32 run. There are no replacement returns. The stack starts
dirty and is checked on return. Peripheral replies, write-protection,
counter strobes and the TG0 update trigger are **modeled**. The four
slow sources and four delay selectors give 16 runs of 11 ROM calls and
49 bus events each.

- Observe the RTC flashboot change, stage setup, hold scaling, feed
  **before** enable, relock and the subsequent TG0 flashboot change.
  RTC and TG0 write keys end at zero. The stage-0 action is RESET_RTC;
  the scaled hold represents 1,224,000 ticks for RC or 294,912 otherwise.
  This is not proof of a running counter or uninterrupted protection.
- The observed SDK/ROM RTC CONFIG0 result is `0xc007ea00`, not
  `0xc0012214` in the earlier synthetic transcript. Width, reset-length
  and CPU-reset fields differ. Both pass the supervised profile mask.
  Neither is the inactive profile in [Blood-owned startup](owned.md).
  The ROM path sets the stage before the hold; the Blood candidate
  sets the hold first while disabled and does not request a sleep pause.
- Project only the resulting register words onto separate compiled Blood
  runs. With otherwise favorable inputs the read-only probe matches four
  RC cases and refuses the other twelve. A TG1 flashboot bit rejects
  all four otherwise matching cases. The SDK function never reads TG1.
  The inactive-only startup refuses all sixteen: no GPIO or watchdog writes.
  This projection is not a continuous boot or proof of any inherited state.

The [physical gate](boot-review.md) stays closed. No programming, pairing,
device access or changes to vendor files are involved.
