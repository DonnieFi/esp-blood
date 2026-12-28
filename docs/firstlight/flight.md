# Flight · a fixed Blood loader for Duet

> This page describes the offline control. See [the separate instrumented run on a physical ESP32-C6](physical-pair.md).

**Offline only.** This is a loader for one known pair of sections, not
a general image format, an update mechanism, a signature verifier or a
hardware proposal. The [board decision](boot-review.md) is unchanged.
Keep the installed bootloader, protection settings and pairing intact.

## Why another loader?

The [passive relay](relay.md) and [USB relay](beacon.md) put their own
code at `0x40820000`. The [confirmed Duet app](duet.md) clears that
address during startup. It also has a separate constant section.
[Flight](../../firmware/flight/main.blood) moves the loader, source
and stack **above** the app and writes two disjoint ranges. The loader
contains the fixed checks, not the app itself or any packets.

All ranges are half-open in this emulated map:

| Region | Start | End (excluded) |
|---|---|---|
| Duet instructions | `0x40800000` | `0x40806214` |
| Untouched gap | `0x40806214` | `0x4080c000` |
| 14 constant bytes + two zero bytes | `0x4080c000` | `0x4080c010` |
| Duet guard page, not cleared | `0x40810000` | `0x40811000` |
| Duet stack and wire clear | `0x40811000` | `0x40852000` |
| Flight code (782 bytes) | `0x40860000` | `0x4086030e` |
| Fixed description | `0x40861000` | `0x40861030` |
| Source instructions | `0x40861030` | `0x40867244` |
| Source constants with padding | `0x40867244` | `0x40867254` |
| Flight stack reservation | `0x4086c000` | `0x40870000` |

The twelve little-endian words are the ASCII tag `DUL1`, 48, the fixed
entry, 2, the text address, 25,108, the constant address, 14, 25,124,
CRC-32 `0x0b38dc38`, zero and zero. These are **comparisons**, never
arguments to a copy routine. The two padding bytes must be zero.
After checking all source words, copy 6,277 words to code and four to
constant storage. Read back and compare each word against its source,
check the CRC over the readback, revalidate the description and padding,
then execute `fence.i` and a fixed call to `0x40800000`. Both CRCs detect
accidental changes; neither authenticates data or prevents changes after
the last read. No recovery, retry or erasure is implied on refusal.

## Build and independently inspect

Use the [Duet prerequisites](duet.md#reproduce-all-three-versions).
From the repository root with a **fresh** tag, run:

```sh
for profile in duet duet_sized duet_confirmed; do
  python3 -B "tooling/build_$profile.py" "$BE" lab
done
python3 -B tooling/build_flight.py "$BE" lab
python3 -B tooling/flight_ledger.py .local/flight-lab --check
python3 -B tests/flight_contract.py .local/flight-lab .local/duet-confirmed-lab
```

The [builder](../../tooling/build_flight.py) requires the reviewed
application, its complete load geometry and all pinned inputs. It uses
the existing relay lowering with the [new linker script](../../firmware/flight/ram.ld).
It does **not** write out an installable image. The
[independent inspector](../../tooling/flight_ledger.py) replays LLVM
linking, optimization, RV32 code generation, linking and disassembly.
It also replays the object relocations against the linked sections, checks
the trap, stack, single outbound target and instruction fence, and
accounts for each file-backed executable byte. The call-site graph checks
the five decision points and fence on the path through the pinned main
function, treating calls as returning. It does not count loop iterations
or establish hardware timing. [Negative controls](../../tests/flight_contract.py)
include a consistent no-op substitution for the fence in **both** object
and executable, ten other accounting and graph controls, and two incorrect
trap-vector readbacks.

| Executable bytes | [Flight](flight.json) | [Duet](duet-confirmed.json) | Sum |
|---|---:|---:|---:|
| Blood roots | 664 | 24,748 | 25,412 |
| Blood standard library | 0 | 132 | 132 |
| Generated glue | 20 | 42 | 62 |
| Handwritten inline assembly | 40 | 36 | 76 |
| Alignment | 58 | 150 | 208 |
| Linked C runtime, vendor objects or unknown | 0 | 0 | 0 |
| Total | **782** | **25,108** | **25,890** |

REA's artifact, ELF note and native export inspections agreed with the
raw ELF headers and the pinned digests for these two little-endian RV32
executables. This is an independent identity check, not a language
classifier. The byte ledgers exclude constants, stacks, all framing and
the chip's immutable ROM. This is **not** a claim that every instruction
on an ESP32-C6 is written in Blood.

## Isolated RV32 transfer

With the same pair, before any ROM experiment:

```sh
python3 -B tests/flight_rv32.py .local/flight-lab .local/duet-confirmed-lab
python3 -B tests/flight_header.py .local/flight-lab .local/duet-confirmed-lab
FIRSTLIGHT_FLIGHT_DIR=.local/flight-lab FIRSTLIGHT_DUET_DIR=.local/duet-confirmed-lab \
  node --test tests/flight.tear.test.mjs
```

The [observer](../../tests/flight_rv32.py) starts at Flight, not ROM.
On each of two dirty RAM fills it checks 25,150 loads and 6,281 stores
in order, separately checking the stack. Each store uses the value the CPU
actually loaded, not a later sample. Both runs cross the instruction fence
and call Duet; this isolated test stops at the first Duet instruction.

The same binary refuses 108 disturbances (32, 8, 24, 16 and 28 at
returns 1–5 respectively). Ten explicit trap entries are separate.
**Eight late destination changes escape the firmware checks.** Only the
observer blocks execution after the last comparison. No atomicity, hardware
protection or recovery is implied. A separate bit sweep covers all 384
descriptor and 16 padding bits: each first-pass change stops at the
corresponding word with no destination store. Tear varies one field or
padding byte and the initial RAM fill on a fresh CPU per trial.

## Reset through the original ROM

The [in-memory encoder and independent reader](../../tests/flight_capsule.py)
use the pinned Espressif 5.7.0 image format. The 26,032-byte fixture
is 832 bytes larger than [direct Duet](duet.md)'s 25,200 bytes. Its two
loads are 784 bytes at `0x40860000` and 25,172 bytes at `0x40861000`.
The latter carries the fixed descriptor and padded application, **not**
a copy of the unloaded gap or either stack. The independent reader rejects
one changed bit at each of 26,032 byte positions and two length changes.
These are **host checks**, not ROM rejection counts.

The [joined test](../../tests/rom_flight.py) starts one emulated CPU
at the [unmodified rev0 ROM](rom.md) reset vector per trial. It checks the
6,515 modeled flash reads, all 6,489 ROM word stores and rereads, the ordered
trace, console output, transfer register, stack and trap/interrupt state.
The ROM calls Flight. Flight checks and copies the two ranges itself,
executes `fence.i` and calls Duet. No host jump or packet producer.
On the good path the observer changes emulator page permissions, not
the guest data or transfer registers. ESP-specific CPU operations, cache,
SPI and digest peripherals still rely on the ROM harness models.

Across two dirty SRAM patterns the 52 reset-origin trials comprise:

| Path | Trials | Required outcome |
|---|---:|---|
| Direct and staged controls | 4 | Same two network objects, eight polls, seven frames (1,502 bytes) and 3,147 slot operations per run. |
| Flight disturbances after ROM readback | 34 | All five firmware refusal codes covered; exact stopping operand and store count, no Duet entry. |
| Destination change after final comparison | 4 | Only the observer stops execution before the call. No firmware credit. |
| Duet length, held-slot, ARP and payload faults | 10 | Stop on the damaged turn without another publication. |

A [separate trace](../../tests/flight_path.py) counts instruction callbacks
and hashes the ordered Duet instruction addresses and widths through
return, stopping at the park address. Both fills gave the same result:

| Boot | ROM | Flight | Duet |
|---|---:|---:|---:|
| Direct | 201,409 | 0 | 2,457,939 |
| Staged | 206,069 | 3,297,806 | 2,457,939 |

The staged path adds 3,302,466 observed steps before the identical
application trace. These are **not cycles or elapsed time**. This cannot
establish watchdog margin, exclusive SRAM ownership, real radio traffic
or physical boot readiness. The [hardware decision](boot-review.md)
remains **NO-GO**. No installable image is produced.

## One-command replay

Use the [Duet prerequisites](duet.md#reproduce-all-three-versions),
the local [pinned ROM ELF](rom.md), and a fresh lowercase alphanumeric tag.

```sh
bash tooling/check-flight.sh flight02 "$BE" "$ROM_ELF"
```

The [script](../../tooling/check-flight.sh) verifies the ROM identity
before building, rejects existing output paths, and builds all three
Duet variants and Flight twice each. It compares the 68 listed artifacts,
four pairs of manifests and Flight bitcode. The two complete Flight ledgers
are independently reconstructed and compared with the published report.
It then checks the isolated loader, runs the Flight and Duet properties,
inspects the fixture, and performs the reset and instruction comparisons.
The [full historical Duet suite](duet.md#reproduce-all-three-versions)
remains separate.
