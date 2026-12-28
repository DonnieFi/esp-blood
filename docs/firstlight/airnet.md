# A Blood station and server behind the frame ABI

**Offline only.** Both endpoints run the same RV32 ELF. A synthetic SRAM
page supplies a role (static server or DHCP station), at most 16 turns,
clock samples, carrier events and one input descriptor per turn. There is
no socket, physical Wi-Fi, frame injection onto a network, radio ABI,
OpenClaw session, installation image or new board result. The [boot gate](boot-review.md)
is unchanged. This is a separate reset-to-park ELF, not the payload of the
[passive SRAM loader](relay.md).

## The packet path

[The new driver](../../runtime/airnet/main.blood) gets its MAC, event bits,
clock, RX, TX and counters from the [compiled frame port](air.md). It reads
back one clock per descriptor so the lease decision, a possible stack restart
and the packet poll all use exactly the same milliseconds. It refuses time
regression and reserves headroom for future deadlines. It sends through
`wifi_rt_send_tx`, then publishes the ticket of the **copied** bytes.
The synthetic consumer captures each READY write synchronously, not by
sampling a final register value. It supplies one dedicated local-rejection
word in simulated port state in addition to the descriptor. Immediate
completion allows two successive sends in a single poll. Held
completion keeps the slot busy across a disconnect; only the correct ticket
frees it. The next turn reports no completion, a release, or a stale ticket.
A blocked send is not magically replayed. Without completion it can
stay blocked indefinitely. This is not a real driver's cancellation policy.

A session change discards the old stack, including its ARP cache and UDP
queues. A latched down/up indication detects a flap even with carrier present
at both polls. A flap with no prior link is invalid. Each down turn uses
and retires a generation, as in the older station: after one down turn,
generation 1 becomes 3 on reconnect. A descriptor with an old generation, no carrier or an
excessive length is released without reading payload bytes. A missing or
repeated positive ticket on an offered frame is an error; it never reaches
the stack. A zero-length descriptor with a fresh ticket releases it before
returning an error. The device supplies **one** descriptor and the adapter allows at
most one queued frame to enter each poll. There is no asynchronous backlog
behind the stack in this model. Correct tags and flap indications are a
contract with the synthetic producer, not proof that a real ISR supplies
them. They cannot distinguish stale packets reintroduced under a current tag.

## Reproduce

Use the [pinned tools](README.md#reproduce-it) and the [reference builds](station.md).
With the [frame-port](air.md) dependencies, Node.js 24+ and
`@anomaly/tear` 0.4.0 installed globally, run the [combined replay](../../tooling/check-air.sh)
with a fresh lowercase alphanumeric tag:

```sh
bash tooling/check-air.sh pair1 "$BE"
```

It builds the two reference ELFs once apiece and each new image twice,
compares all recorded outputs, runs the reference retry checks and exercises
both new ELFs and the frame-ring property. For the individual checks from
the repository root (fresh output names):

```sh
python3 -B tooling/build-network.py "$BE"
python3 -B tooling/build-network.py "$BE" --station
python3 -B tests/station_contract.py .local/network .local/station
python3 -B tests/station_peers.py .local/network/net.elf .local/station/net.elf
python3 -B tooling/build_airnet.py "$BE" first
python3 -B tooling/build_airnet.py "$BE" second
cmp .local/airnet-{first,second}/provenance.json
cmp .local/airnet-{first,second}/air.elf
d=.local/airnet-first
python3 -B tests/airnet_contract.py "$d"
python3 -B tests/airnet_rv32.py "$d"
python3 -B tests/airnet_cases.py "$d" .local/station/net.elf
python3 -B tests/airnet_peers.py "$d" .local/network/net.elf .local/station/net.elf
```

The [build](../../tooling/build_airnet.py) takes the unchanged pinned
`blood_net` sources, inserts the three existing station helpers verbatim,
lowers four numbered user shards and links the [same adapter](air.json).
[Independent checks](../../tests/airnet_contract.py) compare the staged
inputs and shared roots, replay the shard link and compiler pipeline, and
repeat the raw ABI and ownership tests on the integrated ELF.

| [Linked provenance](airnet.json) | Executable bytes |
|---|---:|
| Lowered Blood roots including startup and stack | 25,692 |
| Blood standard-library routines | 132 |
| Generated glue | 42 |
| Inline assembly | 36 |
| Alignment | 230 |
| C runtime / vendor objects / unknown | 0 / 0 / 0 |
| **Total** | **26,132** |

This is **2,560 bytes more** executable code than the [23,572-byte
station](station.json). Different entry roots, the additional server role,
code layout and optimization affect that delta. It is not the size of a
radio driver. Separate from RX: 28 read-only bytes, 128 KiB stack reservation
including a 4 KiB guard, 24 KiB frame state and a test-only 4 KiB SRAM page.
The deepest observed stack access in the audited five-turn station case was
97,396 bytes below the top, not a bound.

## Reproduced behavior and limits

- [Two startup fills](../../tests/airnet_rv32.py) run from reset to park
  through all 13 frame and lab entries: DHCP, exact UDP reply and ARP.
- [Ten differential cases](../../tests/airnet_cases.py), 72 turns, match
  the independently linked station's attempted bytes, acceptance flags,
  reports and sessions. Additional controls exercise clock rollover and
  wide expiry, stale completions, epoch changes and malformed descriptors.
- [Fourteen dual-CPU pairs](../../tests/airnet_peers.py) exchange 62 staged
  frames (18,204 delivered bytes including retries). On each of two RAM
  fills: the nominal exchange, rejection of each of the five transmissions
  in turn, then no delivery. The receiver gets only the sender's previous
  published copy. The expected bytes and old reference pair are **checks**,
  never inputs to these two CPUs. Each ingress byte is compared against the
  other endpoint's publication on the preceding turn. Rejections here are
  **local send failures**, not loss after delivery. The two-CPU exchange is
  DHCP and ARP; the separate UDP checks use scripted input. Both builds use
  the same stack, so parity is not an independent proof of protocol correctness.
- **Two reference limitations reproduced:** a zero-second DHCP ACK can cause
  an ARP announcement before the application discards the binding. A duplicate
  matching ACK while already bound can extend the lease even without a renewal
  request. The pinned stack is deliberately unchanged for this comparison.
  A deterministic transaction ID is not fresh across cold boots. See the
  [separate policy candidate](lease.md) for the comparison with both lease
  fixes. It does not change this pinned reference.
