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

[Load the two pinned regions](../../tests/c6_rom.py): the 270,742-byte
executable load at 0x40000000 and the 24,488-byte constant region at
0x40048400. Both are read-only, with execute permission only on the
former. Emulator pages are rounded outwards. Do not treat the extra flash segment or zero-fill RAM as mask
ROM. All executable bytes here are **vendor ROM**, beyond
[the app ledger](direct-owned.json). No source-language split of ROM is
inferred. REA independently identified the reference as little-endian RV32.

## Repeat the offline suite

Use the [pinned tools](README.md#reproduce-it), Node.js 24+ and
`@anomaly/tear` 0.4.0. Set `BE` to the pinned upstream checkout,
`ROM_ELF` to the matching local C6 reference, and `IDF_BUILD` to the
[saved SDK build directory](sdk-load.md). This is the root of the exact
ESP-IDF v5.5.7 **build output**, not the SDK installation. Before building,
check that it contains all five inputs:

- `bootloader/bootloader.bin`, `bootloader/bootloader.elf`, `bootloader/bootloader.map`
- `bootloader/config/sdkconfig.h`
- `partition_table/partition-table.bin`

If you lack either reference, run the [direct suite](direct.md#run-both-experiments)
instead. It tests the SRAM handoff, not the ROM boot path. For the full
suite, use the same fresh lowercase alphanumeric tag for all three commands.
The first two create disjoint output directories. No board is required.

```sh
bash tooling/check-firstlight.sh recon1 "$BE" --sdk "$IDF_BUILD"
bash tooling/check-direct.sh recon1 "$BE"
bash tooling/check-rom.sh recon1 "$ROM_ELF" "$IDF_BUILD"
```

[The last command](../../tooling/check-rom.sh) can be repeated with
those existing outputs. It rechecks the reference files, executable-byte
ledgers and seven ROM test programs; it does not rebuild the ELFs,
download inputs, read a device or publish images. Do not substitute a
flash backup, edit the identity pins or interpret a missing file as a
pass. The saved SDK files and ROM ELF are not distributed here.

| Continuous path | Executable code after ROM | Observed result in the model |
|---|---|---|
| [Single SRAM, Arrival](#reset-through-the-original-flash-loader-to-blood) | 1,294 B, no linked C runtime | Cold timer → 16. No application MMIO writes. |
| [Single SRAM, Owned](#reset-through-the-original-flash-loader-to-blood) | 11,278 B, no linked C runtime | RTC flashboot → 34. No application MMIO writes. |
| [Factory, Session](#one-cpu-from-rom-reset-through-sdk-to-blood) | [SDK second stage](baseline-ledger.md) **plus** 9,998 B app without linked C runtime | Good clock samples but no grant → 15. Clock controls → 10 or 11. No app GPIO writes. |

All three paths stop **without** lighting the eyes. The [separate LED
model](owned.md) starts with different watchdog inputs. The byte counts
are linked executable spans, not flash file sizes, performance measures
or percentages of the entire boot chain. These tests do not replace
the [hardware gate](boot-review.md).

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
  resume. Verify the strap-dependent GPIO18–23 IO_MUX operations on supplied
  values and the PLIC requests.
- Count 37 copy and 36 clear records. Check the nonempty extents. Verify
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

## Standard SPI flash selection

```sh
python3 tests/rom_main.py "$ROM_ELF"
```

[Continue on one CPU](../../tests/rom_main.py) from 0x40000000 through
ROM main with reset cause 1 and [strap sample 0xc](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/include/soc/boot_mode.h).
Check the reset-prefix postconditions in place, without setting PC.
Constrain all ROM instruction blocks and data reads to the pinned
ranges including section-backed initializers. Carry the earlier MMIO
writes forward. Other register inputs come from a narrow allowlist with
explicit values and zero for unspecified fields. These are **not**
measurements or a complete peripheral model.

- Require the original call into `ets_run_flash_bootloader` at 0x4001ac7e,
  RA 0x40018bd0 and SP 0x4087e5f0. Reject reads of uninitialized stack
  or retained bytes. For each console state verify two different fills
  and the entire ordered main trace: direction, register, value and PC.
- USB ready: 733 reads and 324 writes. The UART and USB models receive
  the same 95-byte ROM banner. USB busy: 783 reads and 229 writes,
  no USB output; UART still receives the banner. The latter models
  100 cycle reads for 50 delay calls at a fixed increment, **not** a
  measured rate. Neither run writes the modeled flashboot controls.
- Simulate the UART update bit not self-clearing, and separately the
  SPI transaction queue not reporting empty. Each case remains in a
  distinct ROM poll at a 160,000-instruction cap, including at least
  512 consecutive identical reads. No host timeout. The experiment
  observes no expiry or recovery, and no external I/O.

This checkpoint stops **before** reading a flash image. It establishes
the selected routine, not successful loading or physical boot.

## Reset through the original flash loader to Blood

Continue **the same CPU** from reset through normal flash selection, the
ROM's actual copy, its final `jalr a5` at 0x4001b1be, and the compiled
Blood program. Use the two builds from [above](#watchdog-comparison):

```sh
python3 tests/rom_load.py "$ROM_ELF" \
  .local/supervised-arrival-rom1/supervised.elf \
  .local/supervised-owned-rom1/supervised.elf
```

The [loader test](../../tests/rom_load.py) never loads application bytes into
SRAM, reprograms PC/SP at the jump or substitutes a ROM call. It checks
each source read and destination store, ordered rereads and exact contents
against the [pinned single-segment images](direct.md). Both execute at
0x40800000 with inherited RA 0x4001b1c0, SP 0x4087e450, GP 0, mstatus 8,
mie 0 and mtvec 0x40001501. Only after the copy and validation does the
host change emulator page permissions to RX. That is an observation
guard, **not** evidence of physical memory protection.

| Program | Flash reads | Copied bytes | Observed app stack | App reads | Result |
|---|---:|---:|---:|---:|---|
| Arrival | 351 | 1,296 | 56 B | 18 | Park 16 on cold SYSTIMER |
| Owned | 2,847 | 11,280 | 104 B | 24 | Park 34 on RTC flashboot |

Each row ran twice (0xa5 and 0x5a SRAM fills). Both executions per row
require the same ordered peripheral trace, the correct initialized stack
and **zero application peripheral writes**. The 3,260- and 13,720-event
loader traces bind controls, flash fetches, digest I/O and payload stores
and rereads in one stream (direction, address, width, word, issuing PC). The 1,294- and 11,278-byte
executables each have two additional bytes of segment padding. No app
preload, time grant, button, LED, SDK stage, radio or network is involved.

### What the model supplies

- [Synthetic peripherals](../../tests/rom_flash.py) respond to wake,
  write-disable, ID and two status commands. The fixture uses a simulated
  4 MiB ID, DIO, a ready console and a read-only window. It requires all
  256 MMU entries cleared, page zero mapped under program control, then
  all 256 cleared again. The model checks the approved data submitted
  to the digest peripheral and uses Python's standard `hashlib` on the
  complete message. No timing, bus arbitration or physical flash behavior
  is implied. Register references: Espressif v5.5.7
  [SPI memory](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/spi_mem_reg.h),
  [cache](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/extmem_reg.h)
  and [accelerator](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/sha_reg.h).
- Favorable gate and quiet-interrupt samples, a cold SYSTIMER and
  **unchanged** modeled RTC CONFIG0 0x13214 (bit 12 set), HOLD 200000,
  TG0 and TG1 CONFIG0 0x4c000. ROM did not change those words in the
  observed trace. We did not measure these on a board. The owned
  program requires 0x12214 and refuses before servicing a watchdog.
  The earlier [three-frame sessions](owned.md) start under different,
  synthetic assumptions. They did not happen after this ROM handoff.
- Six stalls: wake, write-disable, ID, status, cache freeze and invalidate.
  Each is still polling the corresponding register after a 107,000
  instruction cap, with at least 512 identical trailing reads, the expected
  final PC, at most three instructions since the last read, no SRAM
  payload store or application entry. The cap is not elapsed time, a
  firmware timeout or a demonstration of watchdog recovery.

**Physical NO-GO.** A vendor reference ELF plus these explicit inputs
establishes a control path, not the mask revision, reset state, first
deadline, recovery or electrical behavior of a device. Neither test image
is a replacement for the installed bootloader. See the
[physical gate](boot-review.md).

## Three-segment SDK comparison

Run a separate [reset-to-SDK check](../../tests/rom_sdk.py) on the same
ROM reference and the [pinned v5.5.7 artifacts](sdk-load.md):

```sh
python3 tests/rom_sdk.py "$ROM_ELF" "$IDF_BUILD"
```

The only flash contents here are the 22,064 bytes of
`bootloader/bootloader.bin`. No device capture, partition or application
is supplied. Require an exact esptool parse, compare the three segments
against the SDK ELF loads, begin with dirty SRAM, and verify the actual
source reads, stores, ordered rereads and post-copy contents. Test two
fills; each observes 5,523 flash reads, 5,493 copied words (21,972 bytes
including segment padding), and the same 25,375-event loader trace.

The ROM jumps to 0x4086b91a, with RA 0x4001b1c0 and SP 0x4087e450.
The SDK saves that return address at 0x4087e44c and calls
`bootloader_init` at 0x4086b99c with SP 0x4087e390 and RA 0x4086b92e.
The 280 bytes of SDK BSS are **still dirty**. No emulator-supplied
stack or BSS clear at this handoff.

This first-call test deliberately stops there. The [separate SDK
replay](sdk-entry.md) uses SP 0x4087c600, which is 7,760 bytes lower at
entry. Its findings are conditional on its synthetic initial state.
Do not splice those traces into an end-to-end measurement or infer that
either stack is safe on hardware.

## SDK initialization with actual ROM service calls

[Continue from reset](../../tests/rom_init.py) through the SDK's
`bootloader_init`, including the original C6 ROM code it calls. No
return stubs, replacement stack, host clear of BSS or debugger PC edits.
The two runs use **one** synthetic hardware profile, with different
SRAM fills. They stop at the successful SDK branch at 0x4086b934.

```sh
python3 tests/rom_init.py "$ROM_ELF" "$IDF_BUILD"
```

- Both runs made 64 entries into the ROM vector page, 15,358 SRAM
  accesses and 2,788 register accesses during initialization. Verify the
  full ordered RAM/register trace, including issuing PC and data, plus
  the six mapped header words. The SDK clears all 280 B of BSS via
  ROM code. Its deepest observed stack data access is 544 B below
  the inherited SP, not a worst-case bound. A clock configuration
  load at 0x4086bb9e reads four bytes at 0x4087e358 written earlier
  by the ROM. This is checked reuse, not a new clean stack.
- The six [region requests](regions.md) and the modeled clock-scale
  transition 16,384 → 32,768 match the earlier entry experiment. The
  synthetic console receives 257 USB bytes. The actual ROM populates the
  flash descriptor at 0x4087fa08, not the synthetic 0x4087f000.
  Startup makes four flash-status requests in addition to six user
  commands. The SPI control words also differ from the earlier fixture:
  e.g. the ID request uses 0x900000c0, not 0xb0000000. The SDK changes
  the speed nibble of the **RAM** header, not the read-only flash frame.
- The modeled RC path reproduces the [49-event watchdog sequence](#watchdog-comparison).
  CONFIG0 ends at 0xc007ea00, hold 612,000, SWD autofeed enabled,
  locks closed. TG0 ends at 0x48000; TG1 retains 0x4c000 including
  flashboot. The real SDK has not issued an application time grant.
- Stall either PLL completion or the first SPI user command. Each
  observer stops on the exact polling instruction after 1,024 matching
  reads. In both cases BSS is cleared and SWD autofeed has already
  been enabled and relocked. RTC, TG0 and TG1 still have their original
  modeled configurations. This is **not** a firmware timeout, proof of a
  working watchdog, or a reason to change the board.

[Peripheral responses](../../tests/rom_board.py), custom CSR effects,
boot inputs, clock progression, write triggers, console and mappings
remain models. A hardware trial still requires the [recovery and
timing gates](boot-review.md).

## One CPU from ROM reset through SDK to Blood

[Continue past SDK initialization](../../tests/rom_factory.py) with the
same pinned SDK, its original factory partition table and the synthetic
[session app](session.md), not a board dump. The test never injects
a grant or writes a PC, stack pointer or executable payload to simulate
a handoff. The core executes both transfers. **The actual SDK second
stage, including C, is present on this path.**

```sh
python3 tooling/build-supervised.py "$BE" --probe session --name supervised-romsession
python3 tests/rom_factory.py "$ROM_ELF" "$IDF_BUILD" \
  .local/supervised-romsession/supervised.elf
```

1. Require the startup checks above, then follow factory selection at
   0x10000. [The model](../../tests/rom_window.py) rebinds the simulated
   flash and digest **peripheral callbacks** after initialization, not
   CPU memory. It retains the earlier mapping and register values.
   The checks cover every byte of the 65,648-byte application frame,
   both passes over the 10,000-byte SRAM segment and the exact final
   bytes including two padding bytes. All remaining bytes in the
   64 KiB window plus the next 16 mailbox bytes retain their initial fill.
2. Require 175,787 ordered events between initialization and the final
   SDK jump: 116,668 SRAM accesses, 6,715 register accesses, 32,901
   flash reads and 19,503 digest-peripheral events. Software and
   hardware assumptions are separate: the SDK and ROM execute, while
   the model supplies read-only flash, whole-message hashing, synthetic
   counter and fixed non-entropy samples, cache and analog responses.
   The SDK selects and checks its inputs; there is no substitute return
   from an SDK or ROM function.
3. At 0x4086fc6a the SDK jumps to 0x40800000. The application inherits
   SP 0x4087e200, RA 0x4086fc6c, GP 0, mstatus 8, mie 0 and mtvec
   0x40001501. The harness grants emulator RX permission to the copied
   pages only after checking the bytes and bounds execution to 9,998
   instruction bytes. It checks initialized stack data and the actual
   four mailbox words separately. Each case executes 64 self-jumps at
   `park` with the refusal code and stack intact. This finite observation
   says nothing about subsequent watchdog expiry.

| Input | Peripheral reads | Timer writes | Mailbox reads | Observed app stack | Blood result |
|---|---:|---:|---:|---:|---|
| Favorable clock samples, fill 0xa5 | 174 | 14 | 4 | 192 B | 15, no grant |
| Same samples, fill 0x5a | 174 | 14 | 4 | 192 B | 15, no grant |
| APB gates closed | 11 | 0 | 0 | 120 B | 10, clock refused |
| First snapshot remains pending | 120 | 4 | 0 | 168 B | 11, poll limit |

The positive clock inputs use the documented all-ones PMU clock state
and cold SYSTIMER as **samples**, not observations. Unchanged values
are read from the shared model. Only snapshot progress and changing
counter values are scripted in the application phase. The first two
runs enable SYSTIMER and request samples; they are not read-only
application runs. None of the four writes a GPIO, LED, radio or watchdog
register **from the application**. The SDK does configure peripherals,
including watchdogs and console routing. TG1 flashboot remains set,
but refusal occurs earlier; no output was requested or decoded.

**What this proves:** under the stated inputs the ordinary SDK path
reaches the compiled Blood refusal without any invented time issuer.
It does not turn the [older granted run](sdk-entry.md) into a physical
boot. There is no trusted remaining-time measurement, guarantee of
recovery, or installation approval.
