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

## From the reset vector to ROM main

```sh
python3 tests/rom_reset.py "$ROM_ELF"
```

[The prefix check](../../tests/rom_reset.py) starts at the actual reset
vector, 0x40000000. It stops at 0x400188d0, **before executing ROM main**.
The ELF's 18 initialized-data sections are not part of its executable
load. Use the ROM's copy table to place those bytes at their ROM **source**
addresses in the adjoining page tail. Check section membership, range,
size and non-overlap. The CPU, not the host, initializes SRAM.

- Two reset-cause inputs, three strap samples and two poison fills give
  12 independent runs. They exercise the normal reset prefix, not deep-sleep
  resume. Verify the exact strap-dependent mux operations and PLIC requests.
- Check 37 copy and 36 clear records including zero-length entries. Verify
  every one of the 1,435 word stores: 1,032 initialized bytes and 4,708
  cleared bytes. Compare **all** 512 KiB of SRAM at main. The 332-byte
  `.bss_slc` section and the 568-byte gap between `_dram0_0_end` and
  `_data_start_interface` retain the poison. Do not assume all memory
  above SP was initialized. Ten intentional SRAM discrepancies, including
  both ends of each untouched range, fail the host check.
- Require SP 0x4087e610, GP and mie zero, mtvec 0x40001501 and the
  emulator's mstatus 8. Unicorn 2.1.4 raises five illegal-instruction
  events for writes to CSRs 0, 4, 0x800 and 0x801. Check each instruction,
  PC and source value; execution is already at the successor. No host PC
  writes or substitute jumps. We record the requests, **not** their
  physical effects. Other exceptions fail.

This is an independent reset-prefix experiment. There is no flash load,
peripheral driver, board or application handoff in this test.
