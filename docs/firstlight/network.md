# Blood networking without a radio

**An offline RV32 experiment, not an ESP image.** The processor starts at
the ELF entry point, sets its own stack and trap vector, constructs a real
`NetStack`, polls virtual frames and returns to its own park loop. There
is no host networking, PHY, Wi-Fi driver, provisioning or OpenClaw code.
It is a separate build, not a feature added to the LED program.

## Reproduce

Use the [pinned tools and local BE checkout](README.md#reproduce-it), then
start with two fresh directory names under `.local/`:

```sh
set -euo pipefail
python3 -B tooling/build-network.py "$BE"
python3 -B tooling/build-network.py "$BE" --name network-repeat
cmp .local/network{,-repeat}/net.elf
cmp .local/network{,-repeat}/provenance.json
elf=.local/network/net.elf
python3 -B tests/network_contract.py "$elf"
python3 -B tests/frame_rv32.py "$elf"
python3 -B tests/network_wire.py "$elf"
python3 -B tests/network_dhcp.py "$elf"
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
node --test tests/network.tear.test.mjs
```

The [proof](network.json) includes the tool versions, SHA-256 of the nine
unmodified [nskier/blood-esp blood_net files](https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/net/blood_net),
our [frame adapter](../../runtime/ether/main.blood), [memory loops](../../runtime/moves/moves.blood),
lowered roots, machine code, map and disassembly. The source dependency is
read from the pinned commit, not copied into this repository. The ordinary
upstream builder and runtime are not invoked. The only constant imports are
zero and broadcast MAC/IPv4 arrays, matched to the compiler's constant shards.

## What the ELF contains

The [inspection](../../tooling/network_ledger.py) reconstructs all relocated
executable sections from the sole object, checks function ranges, direct
branches, call pairs, return encodings and the reset sequence, and assigns
each executable byte once. This is compiler **root** provenance, not author
credit or a literal source-language percentage. Inlined instructions belong
to their surviving roots except for the explicitly identified machine glue
and inline assembly.

| File-backed executable bytes | Count |
| --- | ---: |
| Blood roots, including the upstream stack | 22,128 |
| Blood standard-library slice comparison root | 132 |
| LLVM glue: MMIO, byte I/O, early store, address materialization and three hard stops | 42 |
| Inline RV32 assembly | 36 |
| Alignment | 210 |
| C runtime / vendor archives / unknown | 0 / 0 / 0 |
| **Total RX** | **22,548** |

Separate: 14 bytes of read-only constants and a 128 KiB stack reservation
(124 KiB usable in the simulator, 4 KiB deliberately unmapped). No other
writable segment, allocator, thread-local state or undefined symbol. The
fixed 16-entry DHCP table selects a slot, not a heap allocation.
The Blood copies implement the two **non-overlapping** compiler memory
operations used here, not a general libc. Only pointer types and calling
conventions are adapted at the IR boundary. Standalone ILP32 calls check
the returned address, saved registers, zero count without a dereference,
byte order, unaligned input, high bits in the fill value and both guards.

Scalar field writes can leave record padding untouched. The first prototype
read 108 not-yet-written bytes inside compiler copies on an empty poll.
[Blood reset](../../runtime/ether/start/reset.blood) now writes 31,744 zero
words before assigning SP. The simulator checks every address and value,
then checks data accesses separately. The deepest data access after the
clear was 97,188 bytes below the stack top in the empty and 32 full-frame
cases. This is **not** a worst-case stack bound or a measured ESP timing.

## Virtual port contract

A run supplies 1–16 polls with nondecreasing 32-bit millisecond timestamps,
no wrap. Mode 0 uses the upstream static address and DHCP server defaults;
TCP port zero is **not** a disable switch. Mode 1 starts the DHCP client.
Use only synthetic, isolated inputs. No port connects to a socket.

* Carrier must read exactly one. RX consumes one length and exactly that
  many bytes. Invalid lengths above 1,536 consume one dropped descriptor
  without reading payload, end this drain and defer later frames to the next
  turn. Upstream drains up to 32 nonempty frames per poll.
* TX is staged separately, committed only on acceptance value one. The
  host records exact bytes, including rejected attempts. RX/TX counts are
  cumulative, but the polled count is per turn. An uninterpretable frame
  can be consumed and counted without a response.
* The synthetic MMIO, memory map and startup do **not** represent a radio,
  ROM handoff or hardware memory protection. The [physical hold](boot-review.md)
  is unchanged.

## Ethernet replies

The [independent byte oracle](../../tests/network_wire.py) packs network-order
fields and checks the RFC 1071 sum against a fixed vector. A broadcast ARP
request must produce one specific 42-byte unicast reply. Five consecutive
ICMP echoes check sequence and identifier, IP IDs, options, trailing bytes,
odd lengths, embedded zeros and the 1,500-byte IP boundary. The longest
reply is 1,514 bytes, excluding Ethernet FCS. These are FIFO frames, not
physical signals.

Both RAM fills give identical bytes. Rejected transmissions do not erase
queued requests. A valid frame followed by shorter frames must not reuse
stale bytes. All 85 nonempty strict prefixes of the two reference requests
and 25 other negative cases must be **consumed**, not just left queued,
without an attempted reply. They cover destination, packet type, header
shape, lengths, checksums, fragmentation and an over-MTU echo.

## DHCP baseline and limits

A [byte-only peer](../../tests/network_dhcp.py) supplies the offer, lease,
renewal ACK and negative acknowledgement. In client mode the unmodified
stack emits the exact 342-byte DISCOVER and REQUEST frames, with IPv4 and
UDP checksums, then announces the assigned address and answers ARP. The
13-turn trace checks the 60-second renewal boundary for a 120-second lease,
a 5-second renewal retry, re-ACK and a negative acknowledgement followed by
rediscovery. Separate fixtures cover absent link, rejected sends and seven
unrelated or incomplete responses. In this build the 1,500 ms retry clock
advances even if the carrier or acceptance is missing. Losing an announcement
does not undo an accepted lease.

**Observed gap:** in the unmodified client a silent peer does not cause the
address to expire. At the 60-, 120- and 121-second lease deadlines the
simulated client still answered ARP. Short leases below 120 seconds did not
trigger renewal at half life. This is an observation of the pinned revision,
not desired behavior or evidence of complete DHCP support.
