# First Light · verified load using the saved SDK

**Simulation only.** A separate check from [app framing](image.md).
Run [the test](../../tests/sdk_load.py) with the timer ELF and the same
[saved v5.5.7 build](loader-reference.md) used for layout inspection:

```sh
python3 tests/sdk_load.py "$IDF_BUILD" .local/standalone-timer/standalone.elf
```

This optional check requires those exact build products, not a device
dump. They are not distributed here. The bootloader ELF SHA-256 is
`1b2b70c527d5fc99369830a2acff30ec5c1ca696f7fab98e5b522d75ac921b7f`.
All three packed segment payloads match the corresponding ELF bytes, with
two trailing zeros for word alignment. REA identified this as little-endian
RV32. The SDK loader is separate from the Blood application.

## What ran

Unicorn runs the saved loader's `bootloader_load_image` at `0x40870d0e`
with the reference factory offset and length. It executes the original
flash-read, MMU, segment, copy and verification routines. The hooks at
`0x40870b44` and `0x40870c94` observe the checksum and digest decisions;
they do not supply the verdict. Both comparisons pass, the actual ROM
comparison inputs equal the complete 32-byte appended and computed digests,
and the SDK returns zero. The test checks all 264 bytes of metadata,
the entire first 64 KiB of SRAM (including untouched gap and dirty stack),
stack alignment and all twelve callee-saved integer registers.

Ten one-byte changes go directly to the SDK, **not** via Python's
[image parser](../../tests/app_frame.py). Invalid magic, chip, descriptor
and mapping fail early. Damage to RX, mapped data or checksum fails XOR.
Changing the first, middle or final digest byte passes XOR and fails SHA.
All failures clear the metadata. The test makes no claim that partially
loaded SRAM is erased after failure.

## What was supplied

- Unencrypted, unsigned synthetic revision-zero development profile,
  no attached debugger, power-on reset reason and the selected slot.
- Read-only flash translations driven by the SDK's own 64 KiB MMU writes,
  modeled cache enable/disable, synthetic timer and random inputs. A hash
  update spans two pages. No silicon cache, power or timing simulation.
- ROM return stubs for library calls and service models, including
  incremental SHA-256 via Python's standard library. The context address,
  mode and lifecycle are checked; the ROM's private state is not emulated.
  Logging is discarded. Three target-specific cycle-CSR reads receive
  synthetic advancing values.
- Initialized loader BSS and an aligned stack. This test ends at the
  verifier return. It does **not** exercise ROM reset, SDK early init,
  partition selection, final mappings, entry, watchdog service or LEDs.

The [continuous factory test](sdk-handoff.md) covers the next boundary.
The result is SDK compatibility for one fixture, not authenticity, a
hardware safety decision, or a reason to replace the existing bootloader.
See the [physical blockers and operator plan](boot-review.md).
