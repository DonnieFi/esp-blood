# Duet · two Blood network stacks on one RV32 CPU

**A deterministic offline self-test. Not Wi-Fi or a hardware result.**
The [previous test](wake.md) needed two CPUs and a synchronous host
producer. [This application](../../runtime/duet/main.blood) owns both
endpoints, the clock values and the byte transfers. There is no frame
input page, host tick, device, socket, live network or OpenClaw node.
This is a separate ELF, not a radio driver, a bootable distribution
or a change to the [board decision](boot-review.md).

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
