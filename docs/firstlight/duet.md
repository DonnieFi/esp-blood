# Duet · two Blood network stacks on one RV32 CPU

> This page describes the offline control. See [the separate instrumented run on a physical ESP32-C6](physical-pair.md).

**A deterministic offline self-test. Not Wi-Fi or a hardware result.**
The [previous test](wake.md) needed two CPUs and a synchronous host
producer. [This application](../../runtime/duet/main.blood) owns both
endpoints, the clock values and the byte transfers. There is no frame
input page, host tick, device, socket, live network or OpenClaw node.
This is a separate ELF, not a radio driver, a bootable distribution
or a change to the [board decision](boot-review.md).

## Reproduce all three versions

The [offline replay](../../tooling/check-duet.sh) builds the control,
the [length-only change](#a-checksum-does-not-establish-the-frame-boundary)
and the [confirmed version](#a-ticket-can-be-present-without-a-successful-send)
twice each. It checks every listed output against the matching
ledger and independent build, then runs the direct, fault, property
and [original ROM](#cold-reset-not-a-host-jump) checks below.
Use the pinned [standalone tools](README.md#reproduce-it), GNU patch,
Unicorn 2.1.4, pyelftools 0.32, esptool 5.7.0, Node.js 24+,
`@anomaly/tear` 0.4.0 and the unmodified [C6 rev0 ROM ELF](rom.md).
Choose a fresh lowercase alphanumeric tag.

```sh
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
bash tooling/check-duet.sh lab1 "$BE" "$ROM_ELF"
```

## Build and inspect

Use the [pinned tools](README.md#reproduce-it), GNU patch and the
pinned local checkout in `$BE`. Start with a fresh lowercase alphanumeric
tag. The [builder](../../tooling/build_duet.py) reads the nine original
files from [nskier/blood-esp](https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/net/blood_net)
by commit, checks them and stages the [two reviewed DHCP changes](lease.md)
only in the output tree. See the [upstream notice](../../runtime/lease/LICENSE.blood-esp).

```sh
python3 -B tooling/build_duet.py "$BE" one
python3 -B tests/duet_contract.py .local/duet-one
```

The [contract](../../tests/duet_contract.py) checks the [published hashes
and ledger](duet.json), then repeats the link of the LLVM modules,
optimization, object emission and ELF link independently of the builder.
The [byte inspection](../../tooling/duet_ledger.py) checks the actual
instructions, relocations, boundaries, calls and single object input.
An independent REA inspection of the reference artifact identified
the same little-endian RV32 ELF and SHA-256. REA is not the source
of the language attribution.

| Executable range attribution | Bytes |
| --- | ---: |
| Blood roots, including both stacks and memory loops | 24,654 |
| Blood standard library | 132 |
| Generated glue and access primitives | 42 |
| Handwritten inline assembly | 36 |
| Alignment | 244 |
| C runtime / vendor objects / unattributed | 0 / 0 / 0 |
| **File-backed executable span** | **25,108** |

These are linked byte ranges, not a source line count or proof of a
100% Blood board. Inlining can mix mechanisms within a function.
Fourteen read-only bytes and the following non-file-backed workspace
are separate. No ROM bytes are credited to Blood.

- A 256 KiB stack reservation starts at `0x40810000`, including a
  4 KiB low guard. The stack grows down from `0x40850000`.
- An 8 KiB link reservation starts at that same top address. The
  role alternates with the turn. Each endpoint has one outbound slot
  with a ticket, length, checksum and up to 1,536 payload bytes. The
  sender publishes the ticket last. The receiver requires the preceding
  turn, copies the frame and checks the slot checksum before releasing
  the ticket. This is a lab checksum, not authentication or Ethernet FCS.
  All send attempts count, even rejected ones. Blood also checks the
  complete fifth frame as a gratuitous ARP reply: a later UDP response
  alone would not prove that announcement was valid.
- Startup scrubs both ranges above the guard before establishing SP.
  Despite their historical `esp_mmio_*` names, the word primitives
  here only address SRAM on the tested path. The fixed schedule has
  no concurrent code, DMA, interrupt service or wall clock.
- Four initial SRAM fills reached the park boundary with result zero
  and both tickets clear. A return code alone does not prove the wire
  contents. This is a short, fixed exchange, not a DHCP lifecycle
  test, a latency measurement or an unattended hardware test.

## Who sent the packets?

The [wire observer](../../tests/duet_wire.py) starts at the pinned ELF
entry. It maps only code, constants and writable SRAM above the guard.
No host packet, clock, interrupt, receipt, page producer or MMIO device
is supplied. After 66,560 consecutive zero stores at startup the
observer requires an empty workspace and the expected CPU state. The
two constructor results are disjoint, 48,416 bytes each (the ILP32
`sret` extent). All eight polls alternate those same two addresses.
The lowest observed stack operand was 145,652 bytes below the top;
this is **not** a worst-case stack or call-depth guarantee.

| Sending turn | Sender | Complete modeled Ethernet frame | Bytes |
| ---: | --- | --- | ---: |
| 0 | Station | DHCP DISCOVER | 342 |
| 1 | Server | DHCP OFFER | 342 |
| 2 | Station | DHCP REQUEST | 342 |
| 3 | Server | DHCP ACK | 342 |
| 4 | Station | Gratuitous ARP reply | 42 |
| 5 | Server | UDP `PING` | 46 |
| 6 | Station | UDP `PONG` | 46 |

Turn 7 consumes the response. These are buffer lengths, excluding
physical padding and FCS. The application owns the ten-millisecond
**synthetic** turn spacing. No timing or throughput claim follows.

For each of two opposite fills we observed all 3,147 link operations,
including 1,502 payload-byte stores and the matching 1,502 loads.
Check actual load return values and store arguments at the SRAM
primitives. Only **after** the run, construct expected frames, protocol
checksums and every ticket, length and slot event independently in
Python. Changing one bit in each recorded event in turn produces 3,147
rejections per run; those are observer checks, not firmware faults.

```sh
python3 -B tests/duet_wire.py .local/duet-one
```

## A checksum does not establish the frame boundary

In the original program, change **only** a committed length from 342
to 343 just before a receiving turn. For the first four transfers,
the next SRAM byte is still zero from startup. On two initial fills,
the control read that extra byte and still returned 0 in all eight
runs. The one’s-complement sum does not distinguish this zero
extension. This is a problem for a fixed-size slot contract; it is
**not** a claim that general Ethernet padding is an error.

The [separate extent policy](../../runtime/duet/extent.blood.patch)
requires 342 bytes on the four DHCP turns, 42 for ARP and 46 on
both UDP turns. Both sender and receiver check the scheduled length.
The latter checks **before** its first payload load. On a mismatch
the ticket is not released; the finite self-test stops, it does not
recover or resume.

Use the control build above and the same tag:

```sh
python3 -B tooling/build_duet_sized.py "$BE" one
python3 -B tests/duet_sized.py .local/duet-one .local/duet-sized-one
```

The [builder](../../tooling/build_duet_sized.py) stages the checked
control's stack, startup, memory loops and library, applies one pinned
change to the app and recompiles it. The [candidate ledger](duet-sized.json)
has 24,720 Blood-root bytes, 132 Blood standard-library bytes, 42 glue,
36 assembly, 178 alignment, and zero C, vendor or unknown. The 66 extra
Blood-root bytes displace alignment, leaving 25,108 executable bytes.
This is not a size or speed win. REA also verified its distinct RV32
ELF digest.

The [comparison](../../tests/duet_sized.py) repeats the complete wire
check with the same results. In 98 additional candidate runs (two fills,
seven slots in time, seven wrong lengths each), the first bad turn
returns 2 or 7 without a single payload byte read from that slot.
These deliberate data changes are a simulator-only fault experiment,
not a second producer in the successful exchange.

## A ticket can be present without a successful send

**Use this candidate for the final self-test.** The length check above
does not distinguish a successful send from a refused send when the
occupied outbound slot already carries the ticket the sender expected
to write. On turns 1–4 the length-only control advances before failing.
For example, put 2 in the server's otherwise empty ticket field at
turn 1. The attempt counter reaches 2 but there is no new OFFER.
The control fails on turn 2. After turn 2 the control reads a prior
DISCOVER, and after turn 3 a prior OFFER, each 342 bytes. **No matching-ticket run completed normally.**

The [additional Blood check](../../runtime/duet/tally.blood.patch)
compares the two accepted-frame counters against their separate
expected values on every turn. The [new builder](../../tooling/build_duet_confirmed.py)
retains the control and the length guard. The [final ledger](duet-confirmed.json)
attributes 24,748 bytes to Blood roots, 132 to Blood standard-library
code, 42 to glue, 36 to handwritten assembly, and 150 to alignment.
No linked C runtime, vendor object or unattributed byte. The executable
span remains 25,108 bytes. The separate REA and LLVM checks agree
on the RV32 artifact.

```sh
python3 -B tooling/build_duet_confirmed.py "$BE" one
python3 -B tests/duet_confirmed.py .local/duet-sized-one .local/duet-confirmed-one
python3 -B tests/duet_faults.py .local/duet-confirmed-one
python3 -B tests/duet_faults.py .local/duet-confirmed-one --sweep
export FIRSTLIGHT_DUET_DIR="$PWD/.local/duet-confirmed-one"
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
node --test tests/duet.tear.test.mjs
```

The [comparison](../../tests/duet_confirmed.py) observes eight delayed
stops in the reference. On both fills the candidate stops on the
affected turn, including all seven occupied-slot positions. The
[host fault injector](../../tests/duet_faults.py) changes one condition
after a real guest publication and checks the return, ticket state,
actual payload reads, attempts and any further writes into either
slot. If a valid input precedes an output failure, its release is
allowed; a second publication is not. This is **refusal**, not retry
or recovery.

- 84 deterministic cases cover tickets, lengths, slot checksums, payload
  bits, occupied destinations and attempt counters.
- 42 separate changes, one per ARP byte, carry a consistent lab sum.
  The receiver still refuses each malformed announcement.
- The sweep alters one bit at each of 1,502 frame-byte positions,
  starting a new CPU per case. It does not exhaust all possible changes.
- The [Tear property](../../tests/duet.tear.test.mjs) adds generated cases.
  It checks the same firmware postconditions on fresh simulated CPUs.
  The explicit first-turn example failed on the length-only control
  before the fix and passed on the final ELF.

A successful complete trace still requires two valid peers and an
exclusive, synchronous link. Nothing here tests RF, real link loss,
concurrent ownership, physical RAM retention or a board watchdog.

## Cold reset, not a host jump

The [frame reader](../../tests/duet_capsule.py) checks a 25,200-byte
**in-memory** C6 encoding of the final program. Compare both segment
headers against independent offsets. Compare the entire executable
region and all fourteen constants. Account separately for two alignment
bytes after the constants. Check the rest of the frame, checksum and
digest. A changed bit at each of 25,200 positions and two length changes
are rejected by this host reader. These are **not** ROM fault tests.

```sh
python3 -B tests/duet_capsule.py .local/duet-confirmed-one
python3 -B tests/rom_duet.py "$ROM_ELF" .local/duet-confirmed-one
```

The [boot test](../../tests/rom_duet.py) starts one RV32 CPU at the
original [C6 rev0 ROM reset vector](rom.md). The ROM chooses its normal
simulated flash path. There is no SDK second stage, Blood relay,
synthetic packet producer, register jump or preloaded application.
The existing ROM model supplies the device responses and checks
the ROM's original call and CPU state. The test constrains all 6,307
flash reads, 6,281 words copied and the same words reread, console
output, and the order of the 28,424 events recorded by the flash
observer. Only emulator permissions change at the handoff.

On two fills, from that call to the return boundary, the program uses
only SRAM for data and reproduces the same eight polls, 3,147 link
operations and seven frames. Ten more reset-origin runs introduce one
disturbance **after** a real publication: the extra DHCP byte, either
of two matching occupied tickets, an incorrect but consistently
checksummed ARP, or a damaged final UDP response. Each stops on the
affected turn without a new publication.

The inherited watchdog samples are recorded, not serviced. This
model does not advance their countdown, deliver asynchronous
interrupts, establish real permissions, or establish a safe execution
time. These trials do not transfer authority to change the loader,
hardware, or the [physical recovery gate](boot-review.md).

## Separate sender checks

The preceding ROM faults disturb a committed slot, not the sender's
arguments. In [84 separate direct runs](../../tests/duet_sender.py),
first observe the actual sending function, caller buffer, 1,536-byte
slice capacity and expected packet. Then alter only the length in
`a3` at function entry. Test six bad sizes on each of seven sending
turns and two fills. The sender records the failed attempt, makes
no further store to either slot, and the app stops on that turn.
These register changes are deliberate fault inputs on an isolated
emulated CPU, **not** part of the ROM proof or successful exchange.

```sh
python3 -B tests/duet_sender.py .local/duet-confirmed-one
```
