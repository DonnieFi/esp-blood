# First Light · C6 boot review

**NO-GO for a physical trial.** The original timed simulator ELF is not an ESP
app image. This original offline review did not pack an image or access a
device. A [later readback](loader-reference.md) confirmed the loader and
partition table on the native10 board, not a First Light boot.

The separate [timer variant now has an offline image fixture](image.md).
The [original SDK path from factory selection to First Light](sdk-handoff.md)
also runs in RV32 with modeled ROM and peripherals. The [supervised probe now runs from SDK CPU entry](sdk-entry.md) with
modeled ROM calls and peripherals. This resolves the layout, early-init
path and transfer for a simulated profile only. No board boot or permission
to install is implied. The original measurements and gaps follow.

## Verified offline

The timed ELF and all five source/build inputs match [provenance](provenance.json).
Recheck from the repository root with the [existing tools](README.md):

```sh
elf=.local/firstlight/firstlight.elf
llvm-readelf -h -l -S -A -r "$elf"
llvm-objdump -d "$elf"
python3 tests/layout.py "$elf"
python3 tests/timed_rv32.py "$elf"
```

ELF32 little-endian RV32IMAC, no relocations. Both `PT_LOAD` ranges are
half-open; physical and virtual addresses agree.

| RAM range | Flags | ELF file offset | File / RAM bytes |
|---|---|---|---:|
| `[0x40800000, 0x40800714)` · .text | RX | `0x1000` | 1,812 / 1,812 |
| `[0x4080c000, 0x40810000)` · .stack | RW | `0x2000` · NOBITS | 0 / 16,384 |

The gap is not loaded. [Entry](../../firmware/firstlight-abi/entry.s)
at `0x40800000` sets SP to `0x40810000` (16-byte aligned, grows down),
calls `esp_app_main` at `0x4080001c`, then spins at `0x40800010` on return.
[ram.ld](../../firmware/firstlight-abi/ram.ld) rejects static data/BSS;
there are no GP/TP references. No stack payload belongs in flash.

Both fit the ESP-IDF 5.4.2 C6 reference application SRAM window
`[0x40800000, 0x4086e610)` (see `esp_system/ld/esp32c6/memory.ld.in` and
`bootloader/subproject/main/ld/esp32c6/bootloader.ld`). The [saved v5.5.7 loader](loader-reference.md) has no packed segment
overlap. Matching the loader bytes does not establish RAM permissions
or the processor state at handoff.

Nine timed RV32 scenarios reproduced. [layout.py](../../tests/layout.py)
also checks physical addresses and sections. With a stack full of `0xa5`,
a simulated press, TX timeout and recovery clear reached park with `a0=1`
and restored SP. Acknowledgement does not prove dark LEDs; a clock fault
or failed clear can leave them lit.

The [separate startup experiment](../../tests/startup/README.md) links the
same application object under a simulated trap vector. It does not establish
bootloader handoff, physical fault delivery or a watchdog policy.

## Original blockers before packing

- **Loader.** ROM starts the existing second stage, not this ELF. Confirm its
  C6 revision, security and image requirements. The ELF lacks ESP headers,
  segment framing, checksum, image digest and app descriptor. Resolve any
  required flash mapping (upstream descriptor: DROM `0x42000020`, image
  offset `0x20`). Any future image needs independent checks of entry, RAM
  copies, alignment, bounds, integrity and 4 MiB settings. DIO/80 MHz is a
  preflight precedent only; reject the upstream 16 MiB default.
- **Startup.** No IDF startup or upstream early init runs. Verify memory
  permissions, instruction synchronization and stack headroom. Mask interrupts,
  quiesce inherited sources and install a C6 `mtvec` before MMIO. Provide a
  bounded fault path preserving `mcause/mepc/mtval` without replaying TX.
  Park is neither a trap handler nor observable proof of health.
- **Watchdogs.** Nothing services the RTC/LP, super or timer-group 0/1
  watchdogs. Establish inherited states and deadlines; define progress-based
  servicing and bounded failure handling to prevent hangs or reset loops.
- **Clocks.** [Blood](../../firmware/firstlight/main.blood) snapshots SYSTIMER
  unit 0 without establishing clock, reset or enable state. Verify 40 MHz
  XTAL / 2.5 = 16 MHz; VALID cannot detect the wrong rate. RMT targets
  PLL_F80M / 1 then TX0 / 8 (100 ns). Its [legacy divider setting](../../runtime/rmtclock/README.md)
  differs by one bit from the modern driver. Neither proves PLL readiness or rate.
- **Pins.** Check cold/warm reset, RMT RAM ownership, GPIO8 idle low and
  both strap pins. Clearing GPIO9's enable bit alone does not rule out
  inherited peripheral output enable. Require independent waveform and
  fault checks in a later authorized trial, not just TX status.

## Recovery gate · plan only

1. Require owner approval and presence, an app-independent reset/ROM
   download path and a **fresh private backup of the configured, paired
   4 MiB flash** before any trial. Compare all 4,194,304 bytes and SHA-256
   with a second read. Verify the **native10** packed app against its
   trusted digest and the selected slot's app bytes.
2. Confirm the live partition table, selected app, security state and erase
   boundaries. The [prior factory slot](../../README.md) was
   `[0x10000, 0x187000)` (1,536,000 bytes), not a presumed target. Stop on
   uncertainty. No chip erase or changes to bootloader, partition table,
   OTA selection, pairing/configuration or eFuses.
3. For a separately approved app-only trial, compare exact readback bytes
   and SHA-256 **before boot**; check all other sectors against the backup.
   Stop on mismatch, reset loop, missing progress or unsafe output. On
   failure or trial completion, restore the verified native10 app sectors,
   repeat readback and confirm paired operation. Never widen write scope.
