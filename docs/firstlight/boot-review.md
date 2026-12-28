# First Light · C6 boot review

## Current decision · standalone SRAM

**NO-GO for installation.** A separate [single-load experiment](direct.md)
removes the SDK stage and mailbox from the tested path. The [Blood entry](owned.md)
uses a pre-arm clock bracket and checks configuration, timing and ownership
before enabling GPIO8. Those sessions use a simulated inactive watchdog.
[Starting from a vendor ROM ELF](rom.md#reset-through-the-original-flash-loader-to-blood),
the actual RV32 loader copied both probes and jumped to their entry.
The passive probe stopped on the modeled cold timer, and the LED probe
rejected the modeled RTC flashboot default without writing peripherals.
A physical handoff and acceptable inactive profile remain unproved.
Do not clear the flashboot bit to make the experiment work.

The separate [passive survey](inherited.md) keeps both flashboot
profiles intact. A core reset flag can change the report even though
the ROM banner is identical. Closed timer group register clocks may
also prevent a load from completing. Even the most favorable passive
report only parks: it cannot grant a service window or prove a reset.

[Counter controls](owned.md#countdown-and-restart-limits) demonstrate why
identical readbacks and completed LED commands do not prove a running
watchdog. A stale initial count can expire with colour latched. Repeated
power-on conditions can repeat output. For a board trial we still need
a known boot path, a defensible first countdown, reset containment,
verified electrical behavior and an [operator recovery gate](#recovery-gate).
No simulator image is approved.

## Reset and externally latched output

**Still NO-GO.** [Retained-state controls](expiry.md) carried earlier
LED commands and SRAM into new simulated boots. In 24 cases the
previous decoded command was colour and no new RMT command followed.
Even a different modeled GPIO8 enable bit gave the same app refusal.
The ROM touches whole enable and hold registers; no safe pad state,
dark output, countdown, automatic recovery or relock is implied.
A trial needs independent power removal and a way to verify actual
pin and LED behavior under interruption.

## Separate decision · Blood SRAM relay

**NO-GO for installation.** The [two-stage relay](relay.md) runs from
the original C6 ROM in simulation without the SDK stage. Its payload
is the fixed passive diagnostic, **not** the LED program. It adds
177,843 observed instructions before the same report. There is no new
evidence of residual watchdog time, fault delivery, SRAM exclusivity,
electrical safety or hardware recovery. Do not replace the installed
bootloader on the strength of these tests. The app-only recovery plan
below does not authorize a loader change.

## Separate decision · one-shot reset flag

**NO-GO for installation.** The [observable report](beacon.md) tests
a separate fixed relay and app. It never changes clocks, watchdog or
pins. Success requires a scripted console drain, exclusive ownership,
visible cursor updates and enough time for every load. False-ready
and unknown ownership can reach a write; a lost final strobe still
reports submission. A fault can leave a fragment. Neither the ROM's
banner nor an app marker is proof of silicon reset containment. No
change to the installed loader or recovery scope is approved here.

## Separate decision · self-contained network demo

[Duet](duet.md) runs two Blood stacks with a synthetic scheduler on one
emulated C6. The original ROM loads two sections and makes the call.
**Not a physical trial candidate.** The application does not qualify
clocks or service the inherited watchdog. The model has no countdown,
asynchronous execution, Wi-Fi hardware or proof of physical SRAM
ownership. A successful simulation at the sampled register values
does not establish that a board would finish even the initial scrub.

[Flight](flight.md) instead asks that same ROM to load a fixed Blood
loader and an embedded Duet payload. Flight copies and checks the two
Duet sections and makes the second call itself. Both paths yield the
same seven-frame simulation. **The physical decision is unchanged.**
Flight adds work before Duet starts, does not qualify any watchdog
interval and cannot rule out writes after its last comparison. Its
emulator page guards are not evidence of hardware protection.

## Separate decision · RAM-only diagnostic

**NO-GO for hardware.** A [virtual host and the original C6 ROM](ram-usb.md)
transfer the unmodified beacon without an SDK or flash image. Even after
all 196 stores and a real guest call, the documented SLC profile leaves
controller enable 2. CPU masking is not controller ownership. Blood
returns 70 without a USB write. The zero-date contrast is **not** a
hardware recommendation. Neither profile proves an interrupt-free
handoff, USB or DMA ownership, watchdog margin or physical recovery.
No loader or security settings may be changed on this evidence.

## Separate decision · SDK-backed supervised First Light

**NO-GO for installation.** The [USB preflight](../../README.md#what-runs-on-the-board)
is the physical standalone result. The newer application is a separate
[C-runtime-free RV32 simulation](elf-ledger.md). Its loader in this test
is [still the Espressif SDK](baseline-ledger.md). No new board state was
observed. In particular, the app test reads a time grant from modeled
SRAM. **Do not put the test grant, a hard-coded equivalent, or the
mailbox-reading program on a board.**

[ROM reset through the unmodified SDK](rom.md#one-cpu-from-rom-reset-through-sdk-to-blood)
now reaches the same Blood application on one emulated CPU. With modeled
clock progress and no grant, it refuses at 15. Two earlier clock stops
return 10 and 11. The SDK does configure the console and watchdogs;
no application GPIO writes or frames occur. TG1 flashboot is still set.
This resolves instruction continuity, **not** hardware inputs or timing.

| Boundary | What passed | What still stops a board trial |
|---|---|---|
| Image and transfer | [Framing checks](image.md), chip mismatch, damaged app and table controls. [One CPU](sdk-entry.md) ran the original second stage from entry, selected factory, verified and loaded the app, and executed its own jump. | ROM reset, chip revision and security state, real flash access and fresh installed-byte/slot confirmation. Do not replace the loader on this evidence. |
| Startup and traps | [Stackless mask, vector readback and fence](supervised.md), [requested SRAM permissions](regions.md), observed stack data and an externally injected trap during TX. | Actual ROM handoff, interrupt sources, automatic trap dispatch, enforced permissions, worst-case stack and recovery after a fault. RWX is not RX protection. |
| Clocks | [Blood qualifies two counters](dual-clock.md) and can start a known idle SYSTIMER. The SDK requests a frequency change. | No proof of oscillator rate, bus timing, exclusive ownership or remaining time. With PLL or SPI stalled, SDK polling preceded the observed RTC setup. |
| Watchdogs | [Profile and progress guards](watchdog.md); [20 countdown scenarios](watchdog.md#independent-deadline-experiment). Missing grant refuses before pin changes; TG1 flashboot also refuses. | No trusted time issuer. Service writes are not reload receipts. A grant can be well-formed and false. A terminal loop can be followed by watchdog reset and repeated entry. |
| Pins and lights | [Full simulated takeover checks](ownership.md), [timed TX](pacing.md), hold, bounce, deadline and teardown tests. | Actual strap levels, holds, GPIO8 idle, GPIO9 isolation, RMT ownership, XTAL waveform and visible off after faults. A successful decode does not prove an LED is dark. |

The separate [RTC age witness](witness.md) reads no mailbox. On the pinned
path all eight loader snapshots follow watchdog enable, so none is a
start time. Absolute RTC age can bound the interval **at capture only**
under a shared, uninterrupted history and an effective stage-0 timeout.
The same observed reads can hide a late capture or a shorter active
timeout. The diagnostic always parks; it does not supply the missing grant.

**SDK-specific gate:** remove the mailbox from any deployment path.
Establish a bounded time source and a trustworthy minimum service margin
before any output, or refuse. Keep startup and recovery independent of
a working LED, network, app or serial console. The 160 ms synthetic
session is not a human demonstration window. An operator still needs
a separate, reviewed test candidate and recovery rehearsal; see
[recovery](#recovery-gate) below.

## Repeat the offline checks

Run from the repo root using the [pinned tools](README.md#reproduce-it),
esptool 5.7.0 and Node.js 24+ with `@anomaly/tear` 0.4.0 installed globally
(or set `TEAR_ROOT` to its absolute package directory). Use a **fresh**
lowercase alphanumeric tag. Only the second command needs the separately
held [IDF build artifacts](sdk-load.md), including the exact linker map
and matching bootloader settings. The reference check compares selected
config definitions, not the identity of the entire header. The two commands are alternatives:

```sh
bash tooling/check-firstlight.sh local1 "$BE" --app-only
bash tooling/check-firstlight.sh replay1 "$BE" --sdk "$IDF_BUILD"
```

[The driver](../../tooling/check-firstlight.sh) checks twelve app identities,
byte ledgers and controls, the original and standalone simulations,
the in-memory app frame, seven supervised probes and five Tear
properties. The SDK mode additionally checks the second-stage ledger,
watchdog requests, load, handoff, session, permissions, early init and
expiry model. Its success means **offline evidence reproduced**, never
permission to flash. The [header checks](ownership.md), [independent
frame inspection](image.md) and [USB baseline](baseline-ledger.md)
use separate inputs. Tear workers have fixed subprocess timeouts; if a
busy host times out, investigate the worker output and rerun with a fresh
tag. Do not treat a timeout or a skipped property as a pass.

For the [complete ROM replay](rom.md#repeat-the-offline-suite), run the SDK
suite and the direct suite with one fresh tag, then supply the matching
local vendor ROM ELF to `tooling/check-rom.sh`. The tests deliberately
expect no LED output from the power-on profiles.

## Original timed ELF · historical review

This older SRAM ELF is not an ESP application image. A [later
readback](loader-reference.md) confirmed the installed loader and partition
table on the native10 board, not a First Light boot. The separate
[timer fixture](image.md) and [post-init SDK exercise](sdk-handoff.md)
came later. The measurements below describe the original program only.

### Original offline checks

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

### Original blockers before packing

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

## Recovery gate

The [28 December bench check](signal.md) confirmed manual ROM entry
and eight replies to a single SYNC. A separately approved Signal trial
then verified the 17-sector app write, the exact trial state again on
return to ROM and a complete 4 MiB match after restoring native10.
The original paired app reconnected. The USB capture was empty.
This is evidence for **one physical restore**,
not evidence of Signal execution, clearance to use the LEDs or a
replacement for the time bound.

**An accepted image does not qualify a restore.** In the [offline
sector rehearsal](sector-seam.md), the SDK accepted the witness even
when 3,984 adjacent native10 bytes were absent. Verify the entire last
sector, not just the bytes covered by the new image, and compare the
whole device against the expected state. Stop if any other region moved.
This is not an approved image or a physical rollback procedure.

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
