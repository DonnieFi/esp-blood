# First Light · rebooting the standalone network lab

**Offline only.** Original C6 rev0 ROM ELF, synthetic flash and RAM, a
[standalone Blood station](lease.md), no SDK startup, network interface,
radio, OpenClaw node or device. This is not a flash or recovery procedure.
The station uses an SRAM page which exists only under the test contract.
It does not service the watchdog or establish physical memory permissions.
The [hardware decision](boot-review.md) remains **NO-GO**.

## Reproduce the full experiment

Use [the station toolchain](airnet.md#reproduce), the pinned checkout in
`$BE`, GNU patch, esptool 5.7.0, Node.js 24+, `@anomaly/tear` 0.4.0 and
the matching [locally supplied ROM ELF](rom.md). Use a fresh lowercase
alphanumeric tag. No board or captured page required.

```sh
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
bash tooling/check-wake.sh sync1 "$BE" "$ROM_ELF"
```

The [replay](../../tooling/check-wake.sh) builds both programs twice,
compares the artifacts, checks both ledgers, and runs the framing,
boot, held-TX, deadline and peer experiments below. A [Tear property](../../tests/wake.tear.test.mjs)
then starts a new RV32 CPU directly for each generated case, withholding
a valid response at one of 16 turns. Checks include the exact prefix of
consumed packets, ticket releases and published reports in both client
and server modes. This property is not an emulated ROM or radio test.

## Retained input can trigger a new request

The [ROM observer](../../tests/rom_wake.py) starts at the original reset
vector. The ROM selects flash, copies and rereads both segments, then
calls the entry itself. We constrain the exact flash reads, SRAM order,
console writes, clock/watchdog samples, CPU handoff and the app's memory
accesses. The guards are simulator checks. Startup clears 37,888 words
from `0x40811000` up to but not including `0x40836000`. A separate
4 KiB synthetic mailbox there can retain a previous turn.

The unchanged [lease ELF](lease.json) occupies 26,388 RX bytes and 28
read-only bytes, plus headers, alignment and integrity fields for a
26,496-byte in-memory fixture. The [independent reader](../../tests/wake_capsule.py)
checks the profile, exact bytes and order, checksum and digest. One
bit changed at each byte position and two wrong sizes fail **host**
inspection, not necessarily firmware. The model observes 6,631 flash
reads and compares all 6,604 words in both copy and reread.

For each of two SRAM patterns:

1. An all-zero page or a uniformly dirty page returns 1 without starting
   the port. A live producer supplies one client turn and leaves a page.
2. Copy **only that page** into an otherwise new, oppositely filled CPU
   before reset. No producer participates. Repeat after also clearing
   the old output words at offsets 48–87. Both reboots return 0 and
   stage a **new 342-byte DHCP DISCOVER**. Check the actual submission,
   copy, READY store and exact packet bytes, not a stale ticket value.
3. As a positive control a live five-turn producer exercises DHCP, UDP
   and ARP and all thirteen port calls. Observed stack depth: 97,396
   bytes on that path; this is not a worst-case bound.

This demonstrates a missing contract in a synchronous test fixture.
It is not evidence of retention, Wi-Fi traffic or a bug on a board.

With the [pinned tools](README.md#reproduce-it), esptool 5.7.0, local
[ROM ELF](rom.md) and a fresh lowercase alphanumeric tag:

```sh
python3 -B tooling/build_lease.py "$BE" wake1
python3 -B tests/wake_capsule.py .local/lease-wake1
python3 -B tests/rom_wake.py "$ROM_ELF" .local/lease-wake1
```

## A synchronous response, not a radio protocol

A [separate build](../../tooling/build_wake.py) applies one
[Blood change](../../runtime/wake/main.blood.patch) to the **staged**
application. The [previous build](lease.md) remains the control.

1. Blood clears a response word at page offset 88, then writes the
   one-based turn number to OPEN (offset 8).
2. A synchronous producer, if present, supplies descriptor, fault input
   and any payload during the OPEN store hook, then echoes the turn at
   offset 88 **last**. Contents must remain stable for that turn.
3. Blood checks the word before reading even the low timestamp. A
   mismatch returns 2. It does not wait, issue a second OPEN on session
   re-entry, or acknowledge the missing descriptor.

This is not an authentication mechanism, a boot nonce or a concurrent
queue. Old producers that do not send the echo are incompatible.
The header can still start the port and cause OPEN. Indices
restart at 1. Old report bytes and READY can remain visible after a
refusal. A late or dishonest live producer could echo stale contents.
Do not use this design for an asynchronous device or as proof of delivery.

The [candidate ledger](wake.json) and [reference ledger](lease.json)
use the same tool, upstream and ABI pins. Of the **26,388 RX bytes**:

| Linked category | Before | With response |
|---|---:|---:|
| Blood roots | 26,144 | 26,172 |
| Blood standard library | 132 | 132 |
| Generated glue | 42 | 42 |
| Handwritten assembly | 36 | 36 |
| Alignment | 34 | 6 |
| C runtime / vendor / unknown | 0 / 0 / 0 | 0 / 0 / 0 |

The 28 additional Blood bytes consume alignment space. No change to
the 28 bytes of read-only constants. These are linked byte ranges,
not a fraction of the chip or of the ROM. Neither image links a radio.
The [comparison](../../tests/wake_contract.py) reverses the staged patch,
compares stack inputs and unchanged IR, reruns ABI and queue controls,
compares live calls, packets and reports, then tests absent, dropped
and incorrect replies under two RAM fills. Run after the reference above:

```sh
python3 -B tooling/build_wake.py "$BE" wake1
python3 -B tests/wake_contract.py .local/lease-wake1 .local/wake-wake1
```

## Same input, different result

Run the [two-image checks](../../tests/wake_reset.py) after the builds above:

```sh
python3 -B tests/wake_reset.py "$ROM_ELF" .local/lease-wake1 .local/wake-wake1
```

The candidate has its own digest and ROM trace. Repeat all 26,498
host rejection cases. For each fill run **15 original-ROM starts**:

| Starts | Observation |
|---:|---|
| 2 | Zero and dirty headers return 1 without calling the port. |
| 1 | A successful turn leaves an old matching response, 1. |
| 4 | The same page with and without old outputs goes into both images. The reference stages DISCOVER twice. The candidate clears the old echo, reads 0 and returns 2 twice, with only port start and MAC calls. |
| 1 | Deliberately echo 1 **without replacing the data**. DISCOVER is staged again. This is the live-producer limitation, not a successful refusal. |
| 4 | Keep TX 1 pending. Silence, a missing final echo, and an incorrect echo preserve all 24 KiB of port state including TX plus the prior report. A correctly published completion and OFFER release TX and RX ticket 47. |
| 3 | With no payload but a ticket, dropped and wrong replies do not release it. A matching reply allows ingress to release ticket 91 before rejecting the malformed descriptor. |

All of the last three malformed-input trials return 2. We check the
call counts, publication order, data accesses and ownership, not just
the return code.
The initial mode and turn count still come from the synthetic page.

## Two peers from reset

The [paired checks](../../tests/wake_peers.py) start **both CPUs at ROM
reset** with complementary RAM fills. An OPEN barrier supplies only
the other CPU's published bytes from the preceding turn. There are no
scripted packet replies. Time, link and local TX refusal inputs are
still synthetic. Independently constructed packet bytes are assertions,
never input. Compare each peer's ABI calls, attempts, staged copies,
received bytes, reports, releases and lease history with the previous
station run directly on RV32.

- 14 pairs: normal acquisition, each of the first five sends refused
  locally in turn, and no client delivery at all, on two fill pairs.
- Eight pairs: normal renewal, each of the two renewal packets refused
  locally and a second renewal crossing the old deadline, on both fills.
- Total for the ROM-started candidate: **22 pairs, 620 OPENs, 134 frames,
  37,428 bytes** delivered. No live packet capture or radio.

[Five further app-only comparisons](../../tests/wake_edges.py) check
renewal at 60,020 ms, retry at 65,020 ms (not one millisecond earlier),
zero and valid durations, duplicate ACKs, re-entry after a link change,
and stale versus valid TX completions. An ACK at 61,000 ms keeps the
address at 120,020 ms, but the duplicate at 61,001 does not keep it at
181,000 ms. These are **simulated timestamps**, not timing benchmarks.

```sh
python3 -B tests/wake_edges.py .local/lease-wake1 .local/wake-wake1
python3 -B tests/wake_peers.py "$ROM_ELF" .local/lease-wake1 .local/wake-wake1
```
