# Transaction-bound leases on the offline station

A **separate candidate** for the [cooperative frame experiment](airnet.md).
No network interfaces, Wi-Fi driver, sockets, board activity or flash image.
Neither the original application nor the upstream checkout is modified.

## What changed

The unchanged station can announce an address with a zero-second lease and
can extend an existing lease on a duplicate ACK. Both effects are observable
on the reference CPU. Rejecting a bad outcome only **after** a poll is too
late to retract a frame already sent. This candidate checks the decision
inside the Blood DHCP client, before the binding or announcement.

- The [poll delta](../../runtime/lease/stack.blood.patch) snapshots whether
  an earlier submission was accepted. A descriptor latched **before** this
  poll cannot be a reply to a first transmission **during** it. Polls at
  equal times are distinct. A refused retry does not invalidate an earlier
  successful submission. Acceptance is entry into the TX slot, not completion
  or receipt by a peer.
- The [client delta](../../runtime/lease/dhcp.blood.patch) consumes that
  eligibility on OFFER and opens the next window only after the REQUEST is
  accepted. The selected server, source port, offered address, transaction,
  positive duration and explicit well-formed identifying options must agree
  before binding. A zero-address NAK from the selected server while a request
  is outstanding retires the session. A duplicate ACK cannot extend an idle
  binding.
- Renewal chooses a new transaction ID (+256) and reuses it for retries.
  The 16-turn limit keeps this separate from the per-session +1 sequence.
  The IDs are deterministic, **not** fresh across power cycles. This is
  packet correlation, not authentication.
- The legacy cadence and wire format are deliberate limits: renewal starts
  at half the lifetime rounded down to whole seconds, only for leases of at
  least 120 seconds. Retry is 5 seconds (1.5 seconds on initial acquisition).
  This is a directly attached lab peer using broadcast selecting-style
  REQUESTs, not full DHCP renewal/rebinding, relay or general interoperability.
  It requires the server identifier to equal the sender and an explicit
  positive duration on OFFER and ACK.

## Reproduce the comparison

Use the [frame toolchain](airnet.md#reproduce), GNU patch (tested with
2.8), a local pinned checkout in `$BE` and fresh lowercase alphanumeric
tags. From the repository root, run the [complete replay](../../tooling/check-lease.sh)
with Node.js 24+ and `@anomaly/tear` 0.4.0 installed globally:

```sh
bash tooling/check-lease.sh trial1 "$BE"
```

This includes the original frame experiment with its reference observations,
two fresh candidate builds, the source and artifact checks, the 22 paired
runs on the candidate, and [Tear](../../tests/lease.tear.test.mjs). The
[generated cases](../../tests/lease_property.py) cover durations up to the
maximum 32-bit seconds field, clocks on both sides of the low-word rollover
and above 2^63 ms, and the original deadline ±1 ms. They distinguish an
accepted renewal from an unsolicited or stale reply and a locally rejected
request, including whether the previous session may consume an ARP frame.
Each case starts a new RV32 CPU; the verified image is reused.

For just the individual checks:

```sh
python3 -B tooling/build_airnet.py "$BE" control1
python3 -B tooling/build_lease.py "$BE" fix1
python3 -B tooling/build_lease.py "$BE" fix2
cmp .local/lease-{fix1,fix2}/provenance.json
cmp .local/lease-{fix1,fix2}/air.elf
python3 -B tests/lease_contract.py .local/airnet-control1 .local/lease-fix1
python3 -B tests/lease_cases.py .local/airnet-control1 .local/lease-fix2
python3 -B tests/lease_edges.py .local/lease-fix2
# With the reference network and station from the frame experiment:
python3 -B tests/lease_peers.py .local/lease-fix1 .local/network/net.elf .local/station/net.elf
```

[The builder](../../tooling/build_lease.py) reads Git objects at the same
pinned revision and checks source and result digests in a fresh staging
directory. Only the two named files there are changed. The [upstream MIT
notice](../../runtime/lease/LICENSE.blood-esp) is retained. The
[comparison](../../tests/lease_contract.py) reverses the patches to stdout
and checks that the restored bytes equal the originals. It also checks
unchanged frame-port IR, reset, memory, trap, target, constants, linker
script, staged application and queue behavior. Each linked ELF has its own
ledger: [reference](airnet.json) and [candidate](lease.json).

| Executable bytes | Reference | Candidate |
|---|---:|---:|
| Lowered Blood roots | 25,692 | 26,144 |
| Blood standard library | 132 | 132 |
| Generated glue | 42 | 42 |
| Inline assembly | 36 | 36 |
| Alignment | 230 | 34 |
| C runtime / vendor objects / unknown | 0 / 0 / 0 | 0 / 0 / 0 |
| **Total** | **26,132** | **26,388** |

The RX change is **+256 bytes**: 452 more bytes attributed to Blood roots,
196 fewer padding bytes. Read-only constants stay at 28 bytes. This is not a
measurement of flash size, radio memory or wall-clock speed.

## Before and after

[Eight controls](../../tests/lease_cases.py) feed both CPUs the same DHCP
bytes. The final ARP in two cases is intentionally read on only one side:
the CPU which already retired generation one releases it without reading it.

| Input | Reference | Candidate |
|---|---|---|
| Zero-duration ACK | Announces then retires | No binding or announcement |
| Duplicate ACK before original expiry | Extends, answers old ARP | Restarts at original deadline |
| Rejected REQUEST followed by ACK | Binds | Waits for accepted retry |
| Rejected DISCOVER followed by OFFER/ACK | Binds | No selection |
| ACK with no OFFER | Announces then retires | No binding or announcement |
| Other address in ACK | Binds other address | Keeps selection pending |
| OFFER preloaded on first discovery turn | Sends REQUEST immediately | Waits for a later poll |
| Unsolicited NAK while bound | Retires | Keeps valid lease |

Positive cases cover equal-time polls, rejected and previously accepted
retries, two consecutive renewal IDs, an accepted NAK and valid traffic
after 11 ignored replies. The [hardware decision](boot-review.md) is still
**NO-GO**. This lab uses synthetic descriptors and does not test a PHY.

## Renewal without a scripted server

[Two compiled CPUs](../../tests/lease_peers.py) repeat the 14 initial
exchange trials and eight additional renewal cases. On each of two RAM
fills, they exercise a normal renewal, a rejected local REQUEST, a rejected
local ACK and a second renewal beyond the original deadline. A host check
constructs the expected on-wire bytes, including UDP checksum, but supplies
none to either CPU. Only staged bytes are delivered. The eight additional
runs delivered 72 frames (19,224 bytes). A retry uses the same transaction;
a second renewal uses a different one.

[Separate scripted checks](../../tests/lease_edges.py) vary the sending
server, identifier, port, requested address, duration and transaction. They
observe the 119/120/121 s threshold, a held REQUEST, blocked responses,
and an exact release after stale completion. At the original deadline
minus one millisecond a valid renewal can still be accepted. At or after
the deadline the old descriptor is released unread. These are synthetic
timer inputs, not elapsed-time measurements or radio trials.
