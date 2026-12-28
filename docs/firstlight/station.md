# Standalone station policy

**An RV32 network simulation, not a radio or flash image.** The original
[reference client](network.md#dhcp-baseline-and-limits) keeps answering
ARP after an unanswered renewal. This [separate Blood entry](../../runtime/station/client.blood)
uses the same pinned stack without patching it. The reference ELF and
its byte ledger are unchanged.

## Reproduce

Use the [same pinned tools and BE checkout](README.md#reproduce-it) from
the repository root. With Node.js 24+ and `@anomaly/tear` 0.4.0
installed globally, run **both** profiles twice, compare their ELFs and
manifests, run the CPU tests and check both network properties:

```sh
bash tooling/check-network.sh pair1 "$BE"
```

Use a fresh alphanumeric lowercase tag. The [deadline property](../../tests/station.tear.test.mjs)
varies the starting millisecond, lease duration (1 to 4,294,000 seconds)
and distance from expiry (−2 to +2 ms). A timestamp at the deadline must
already be unbound. Times stay inside the 32-bit fixture interval.

For just the station checks, with fresh default output names:

```sh
set -euo pipefail
python3 -B tooling/build-network.py "$BE"
python3 -B tooling/build-network.py "$BE" --station
python3 -B tooling/build-network.py "$BE" --station --name station-repeat
cmp .local/station{,-repeat}/net.elf
cmp .local/station{,-repeat}/provenance.json
python3 -B tests/station_contract.py .local/network .local/station
python3 -B tests/station_rv32.py .local/station/net.elf
python3 -B tests/station_peers.py .local/network/net.elf .local/station/net.elf
python3 -B tests/station_udp.py .local/station/net.elf
```

Compare the [station proof](station.json) with the [reference proof](network.json).
The only additional Blood source file is the station entry. The four
numbered compiler shards are checked for the port, network and Blood
comparison roots and combined; the proof pins all four IR hashes. No host standard library, C runtime, firmware SDK or
vendor archive is linked. See the [reference attribution method](network.md#what-the-elf-contains).

| Station executable span | Bytes |
| --- | ---: |
| Blood roots (including upstream) | 23,152 |
| Blood standard-library root | 132 |
| Glue / inline RV32 assembly / alignment | 42 / 36 / 210 |
| C runtime / vendor / unknown | 0 / 0 / 0 |
| **Total RX** | **23,572** |

## Expiry before input

The device latches one non-wrapping timestamp and carrier indication until
the poll report. It supplies **at most one frame per turn**. The upstream
stack can drain 32, so these are material assumptions. There is no wall
clock, input concurrency, interrupt or actual Wi-Fi connection in this test.

Before polling, the client compares elapsed milliseconds against the lease
duration using 64-bit arithmetic. At or past expiry, or on loss of link, it
returns from the function that owns the entire stack. This retires the IP,
ARP cache, private UDP queues, TCP state and pending work together. A fresh
call constructs a new client with a different transaction ID. These IDs
distinguish this fixture's sessions, not devices or boots. They are not
random. Frame counters span restarts.

* At 1, 60, 119, 120, 121 and 3,600 seconds the client answers an ARP request
  at the last valid millisecond, not at expiry or one millisecond later.
  A new offer and acknowledgement restore service.
* Only a renewal ACK extends the deadline. Check the actual request at
  60,000 ms into a 120-second lease, its 5,000 ms retry and both preceding
  milliseconds. An interrupted carrier, changed address, negative ACK
  (also before binding), delayed old reply and a direct discovery-to-bound
  transition must not retain an old or unoffered address.
* Each session must consume a turn. The test covers 16 absent-carrier
  turns, a maximal 32-bit lease duration and the first invalid turn count.
  The deepest observed data access after stack clearing in the audited
  reacquisition case was 97,300 bytes below the stack top, not a maximum.

**Limit:** the policy can reject an invalid resulting lease, but the stack
can already emit a gratuitous ARP within the poll that handles a zero-life
or changed-address ACK. The zero-life fixture records that announcement
and confirms no subsequent ARP response. This does not prove suppression
of all output within a poll, multi-frame isolation, full DHCP conformance
or physical readiness. The [installation hold](boot-review.md) remains.

## Two processors, one memory-only link

[Run both ELFs together](../../tests/station_peers.py): the reference runs
its static-address DHCP server while the station uses a different MAC. Both
execute continuously from their own reset entries to their own park loops.
At each time read the fixture waits for both peers to complete the previous
turn and delivers **only** the other peer's accepted frame from that turn.
The expected packet builder is used after the run for comparison, never
for delivery.

The station sends DISCOVER, the reference returns OFFER, the station sends
REQUEST and the reference returns ACK. The station then announces the
assigned documentation address by ARP. Check all five frames byte for
byte including addresses, checksums, options and padding. Repeat on two
different memory fills, rejecting each send in turn. Loss of one of the
first four messages triggers retransmission, not a simulated lease.
The fifth loss does not undo the assignment. A thirteenth case refuses
all client sends: the server must read no bytes or issue any reply, and
the station must remain unbound. No RF, wall-clock timing or physical
network is involved.

## One UDP application

The application consumes at most one datagram per turn after a poll that
began and ended on a retained address. Only four bytes spelling `PING`
from the selected documentation peer, to the selected port, receive
a fixed `PONG` via immediate send. A five-byte buffer distinguishes a
four-byte request from one with a matching prefix: the upstream receive
routine reports the **copied** length. This chosen application peer is distinct
from the other test's DHCP server. The fixture is not a service to deploy
or an authentication mechanism. The send is best-effort; no application
retry is queued.

[Byte-level checks](../../tests/station_udp.py) compare the entire
46-byte reply on two RAM patterns, then send twelve unrelated or invalid
datagrams before a valid one. No response may cross a declined send,
expired lease or carrier loss. Also check a fresh reply after reconnect,
UDP lengths on either side of the valid range and IPv4's optional zero
UDP checksum. These are virtual Ethernet frames, not
over-the-air measurements.
