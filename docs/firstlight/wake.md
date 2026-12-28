# First Light · rebooting the standalone network lab

**Offline only.** Original C6 rev0 ROM ELF, synthetic flash and RAM, a
[standalone Blood station](lease.md), no SDK startup, network interface,
radio, OpenClaw node or device. This is not a flash or recovery procedure.
The station uses an SRAM page which exists only under the test contract.
It does not service the watchdog or establish physical memory permissions.
The [hardware decision](boot-review.md) remains **NO-GO**.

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
