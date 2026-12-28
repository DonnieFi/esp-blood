# Loader handoff · build reference and readback

This is a narrower check than the [boot review](boot-review.md).
On 27 Dec 2026, two full flash reads from the paired native10 board
matched the loader and partition table below byte for byte. The
[readback checks](https://github.com/DonnieFi/openclaw-esp-blood/tree/main/recovery)
identify those bytes, not the CPU state at application entry.
**First Light is still a simulation, not a hardware candidate.**

## What the saved build says

The local ESP-IDF **v5.5.7** C6 build differs from the general v5.4.2 linker
reference in the review. Its 22,064-byte second-stage binary has entry
`0x4086b91a`, a valid image checksum and appended digest per esptool 5.7.0,
and a 4 MiB / DIO / 80 MHz header. Packed RAM ranges (end exclusive):

- `[0x4086b910, 0x4086c5b8)`
- `[0x4086e610, 0x40871868)`
- `[0x40875730, 0x40876e04)`

Neither the timed code nor its stack intersects these segments. The
[C6 linker reservations](https://github.com/espressif/esp-idf/blob/v5.5.7/components/bootloader/subproject/main/ld/esp32c6/bootloader.ld)
also start above the 64 KiB experiment window. The build's partition
table describes one factory application at `[0x10000, 0x187000)`.
Non-overlap does not prove that the loader accepts or can start this
program. First Light is still an SRAM ELF, not an ESP application.

## Why the watchdog matters

- The saved bootloader config enables the RTC watchdog with a **9,000 ms
  setting**. Its ELF calls `bootloader_config_wdt`; the stage calculation
  uses nine times the slow-clock frequency. See the
  [C6 loader](https://github.com/espressif/esp-idf/blob/v5.5.7/components/bootloader_support/src/esp32c6/bootloader_esp32c6.c#L173)
  and [watchdog setup](https://github.com/espressif/esp-idf/blob/v5.5.7/components/bootloader_support/src/bootloader_init.c#L84-L94).
- In the normal IDF flow, the default transition before `app_main` belongs
  to [application startup](https://github.com/espressif/esp-idf/blob/v5.5.7/components/esp_system/startup_funcs.c#L180-L189),
  not the loader. Neither First Light entry runs that startup routine.
- If the timer is inherited active, even a functioning idle loop may reset.
  **This is not evidence of a reset nine seconds after entry.** The slow
  clock, time already consumed and other watchdog states at entry remain
  unknown. A loop that feeds a timer without checking progress would hide
  a hang. Require a reviewed, progress-gated service policy, bounded fault
  behavior and independent recovery before a physical test.

## Repeat with build outputs only

The [checker](../../tests/loader_reference.py) pins the two saved binary
digests. They are intentionally not distributed. A different build must
be examined independently; do not replace the pins to obtain a pass.
Set `IDF_BUILD` to that build directory. No device, backup or live
configuration is an input.

```sh
python3 tests/loader_reference.py "$IDF_BUILD" .local/firstlight/firstlight.elf
esptool --chip esp32c6 image-info "$IDF_BUILD/bootloader/bootloader.bin"
llvm-objdump -d --disassemble-symbols=bootloader_config_wdt "$IDF_BUILD/bootloader/bootloader.elf"
```

The checker reads the compiled settings, loader header, segments and
partition entries. It does not authenticate the device, confirm current
partition selection, or replace the private backup and rollback requirements.
