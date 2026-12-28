# First Light · a fixed Blood SRAM relay

**An offline loader for one passive payload, not an installable ESP
bootloader.** It is a new experiment, not a change to the
[USB preflight](../../README.md#what-ran-where), ROM or existing board.
Do not install it. The [physical decision](boot-review.md) remains NO-GO.

## Reproduce the full chain

Use [the pinned tools](README.md#reproduce-it), esptool 5.7.0,
Node.js 24+, `@anomaly/tear` 0.4.0, an unused lowercase alphanumeric
tag and the [local ROM reference](rom.md). This does not use the SDK
second stage, a device, a radio or any saved flash contents.

```sh
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
bash tooling/check-relay.sh duo1 "$BE" "$ROM_ELF"
```

The [script](../../tooling/check-relay.sh) builds each program twice;
compares the lowered roots, objects, manifests and ELFs; replays
the links; and runs the checks below. Two Tear properties exercise
the compiled programs. The [copy property](../../tests/relay.tear.test.mjs)
varies the word position, single changed bit and number of completed
copies. A change to an already copied source word must fail comparison;
a change to a word still to be copied must fail the second CRC. The
corresponding already copied destination is also tested when available.
Explicit examples cover all 16 high padding bits in the last word on
both sides of the copy cursor.

## What the loader does

[Reset](../../firmware/relay/reset.blood) masks interrupts and verifies its
own direct trap vector **before** using a stack. The [relay](../../firmware/relay/main.blood)
checks one fixed descriptor and a CRC-32 over the padded copy of the
[passive survey](inherited.md), moves 324 aligned words and compares all
324 destination words against the source. It also computes the CRC-32
again over the destination readings and rechecks the descriptor and tail.
The expected CRC is compiled into the program, not supplied by the header.

| SRAM start | Role | Bytes |
|---|---|---:|
| `0x40800000` | Passive code destination | 1,294 + two zero bytes |
| `0x4080c000` | Passive stack, grows down from `0x40810000` | 16,384 |
| `0x40820000` | Relay reset, policy and trap | 782 |
| `0x40821000` | Fixed layout descriptor | 32 |
| `0x40821020` | Padded source | 1,296 |
| `0x4082c000` | Relay stack, grows down from `0x40830000` | 16,384 |

The eight little-endian descriptor words are `BLS1`, header length 32,
destination, the same entry, code length 1,294, stored length 1,296,
CRC-32 `0x3453021d` and zero reserved. No input word becomes a pointer,
a copy bound or a branch destination. Failure parks with 1 (layout),
2 (source CRC), 3 (word mismatch), 4 (destination CRC) or 5 (layout
changed). A change after the first check can still cause writes to the
reserved destination before a refusal. There is no retry.

Only after these checks does `fence.i` precede a fixed call to the
[linker symbol](../../firmware/relay/ram.ld) at `0x40800000`. The RV32
AUIPC/JALR pair at `0x40820140/144` computes that address, regardless of
the disassembler's nearest-symbol annotation. A return would park at
`0x40820148`. The two volatile word operations use the existing low-level
intrinsics named `esp_mmio_*`; the program uses them only for SRAM.

**Assumptions:** an intact loader, immutable source, exclusive access to
the destination through transfer, valid CPU access and correct instruction
synchronization. CRC-32 detects accidental errors, not authorship. There
is no protection against a change after the final read. This does not
establish hardware permissions, flash policy, authenticity, a watchdog
margin or a recovery path. Neither app nor relay configures a radio.

## Build and inspect the relay ELF

Use the [pinned standalone tools](README.md#reproduce-it) with a fresh
lowercase alphanumeric tag per build. `BE` is the pinned blood-esp checkout.

```sh
python3 -B tooling/build_relay.py "$BE" r1
python3 -B tooling/build_relay.py "$BE" r2
for f in _start.ll esp_app_main.ll trap.ll machine.o relay.elf provenance.json; do
  cmp ".local/relay-r1/$f" ".local/relay-r2/$f"
done
python3 -B tooling/relay_ledger.py .local/relay-r1 --check
python3 -B tests/relay_contract.py .local/relay-r1
```

Two new builds matched, including all three lowered LLVM inputs. REA
identified the same RV32 little-endian ELF. The [ledger](relay.json)
counts only its 782 executable bytes: 550 attributed to lowered Blood
roots, 20 to stack, vector and volatile access glue, 40 to inline
assembly and 172 to vector alignment. Zero C runtime, vendor archive and
unattributed bytes. The separate app, capsule data, stacks and chip ROM
are not part of that denominator.

[Reconstruction](../../tooling/relay_ledger.py) checks input inventory,
repeats the LLVM pipeline from lowered user roots, replays relocations,
and matches loaded bytes, disassembly and symbols. This is attribution
by lowering and explicit instruction boundaries, not a source map or
proof about the compiler. A narrow control-flow check treats calls as
returning, finds just one external call, and checks the layout, CRC,
comparison and fence sites on the route to that call. It is not a formal
proof of the loops. [Controls](../../tests/relay_contract.py) inject
trap state without a usable stack, check two incorrect vector readbacks
and challenge the byte and control-flow checks with 13 mutations.

## Run the relay in isolation

```sh
python3 -B tooling/direct.py inherited ia --build "$BE" --check
python3 -B tests/relay_rv32.py .local/relay-r1/relay.elf .local/supervised-inherited-ia/supervised.elf
```

The [CPU witness](../../tests/relay_rv32.py) loads only the relay ELF,
a read-only source fixture and dirty memory. No peripheral pages or payload
stack are required. The reset entry runs with a bad stack pointer and
interrupts initially enabled. The witness checks:

- The two successful fills (0xa5 and 0x5a) each made 1,638 ordered word
  accesses outside the initialized relay stack: 9 layout, 324 precheck,
  648 copy, 648 compare and 9 recheck. Observed stack depth: 44 bytes,
  not a worst-case bound. All destination bytes beyond the copy stayed
  unchanged.
- Only after the actual `fence.i` retires does the host check the entire
  destination and source again and enforce RX on the destination page.
  This permission change is an **emulator guard**. The CPU executes the
  call; the witness stops at the first application instruction with the
  expected link register and relay stack still live. It never sets the PC
  to the application.
- Each of the following 1,840 cases must stop at the predicted access,
  restore the stack on return and park with the exact code. Faults are
  changes to simulated SRAM made by the test, not by a device.

| Fault point | Cases | Stop | Destination writes |
|---|---:|---:|---:|
| Initial header or tail pad, every bit | 272 | 1 | 0 |
| Source before first CRC | 324 | 2 | 0 |
| Destination or source after copy | 648 | 3 | 324 |
| Source between first CRC and copy | 324 | 4 | 324 |
| Header or tail pad before last check | 272 | 5 | 324 |

Each payload series touches every word with **one** cycling bit, not every
bit of every word. The source change between validation and copy shows
why comparing two equally changed copies is insufficient: the second CRC
refuses even when they compare equal.

Four additional runs supply trap state at different phases. The actual
handler records it and parks without a stack. Automatic fault delivery
on silicon is not modeled. Two late changes to the first source or
destination word after the last comparison were caught **only by the
witness**, not the program. Exclusive ownership is a real requirement.

## From the original ROM to the passive report

Use the [pinned Espressif rev0 reference](rom.md) and the builds above.
The ROM ELF remains external. No fixture is written as a flash image.

```sh
loader=.local/relay-r1/relay.elf
app=.local/supervised-inherited-ia/supervised.elf
python3 -B tests/relay_capsule.py "$loader" "$app"
python3 -B tests/rom_relay.py "$ROM_ELF" "$loader" "$app"
python3 -B tests/rom_blank.py "$ROM_ELF"
```

[Espressif's serializer and a second reader](../../tests/relay_capsule.py)
agree on a 2,192-byte in-memory C6 image. It contains a 784-byte padded
relay and a 1,328-byte descriptor-plus-source. The two readers agree on
the segment layout, checksum and image digest. The independent host
reader rejects one cycling bit in every byte, one missing byte and one
extra byte: 2,194 **host** controls. These are not ROM rejections.

[The full path](../../tests/rom_relay.py) starts once at the C6 ROM
reset vector. The same RV32 core runs all three programs. The original
SPI loader reads simulated flash 555 times, copies both segments, reads
them back and selects `0x40820000`. Both console streams and 4,326
ordered loader events are checked. The loader reads a synthetic image,
not flash on a board. The ROM performs peripheral writes; neither
Blood program does so.

| Consecutive control points | Observation |
|---|---|
| `0x4001b1be` → `0x40820000` | Original ROM call into the Blood relay |
| `0x4082013c` → `0x40820140` → `0x40820144` → `0x40800000` | Relay fence, fixed call and passive application reset |

No caller-supplied application PC, stack, return address or injected
copy. The relay starts with ROM's stack pointer `0x4087e450`; the
two programs install their own separate stacks and trap handlers.
At the app's first instruction the relay vector is still installed,
interrupts are masked, SP is `0x4082ffe0` and RA is `0x40820148`.
The application must perform its own reset sequence. There is a short
window before either program installs its own vector. The relay does not
inspect pending IRQs, reset cause or a watchdog deadline. Its CRC covers
the padded app only, not itself or the descriptor. A refusal after copying
leaves the untrusted destination in SRAM and neither stack is scrubbed.
All parks are silent loops. Host permission changes are observation
guards; they establish neither hardware permissions nor DMA exclusion.

Two initial RAM fills reproduce the [same report distinctions](inherited.md#from-the-reset-vector):
43 for the reset flag, 48 or 50 for the first returned closed group
clock, and 60 only with the favorable two-group fixture. These are
external register inputs, not a discovery of power-on defaults. Eight
representative SRAM faults **after ROM loading** per fill reach relay
stops 1–5 without executing the app. These include changing an already
copied destination and an as-yet unread source padding bit halfway
through the copy, and a last-word destination padding bit before compare.
Across both fills: eight reports, sixteen relay refusals, two late
destination changes rejected only by the observer. None of the reports
authorizes a hardware action.

### Cost of the extra stage

| Same fully readable input | Direct from ROM | With relay |
|---|---:|---:|
| Simulated image bytes | 1,376 | 2,192 |
| Instruction observations before first relay/app entry | 69,689 | 83,046 |
| Relay instructions | 0 | 164,486 |
| App instructions to park | 990 | 990 |
| Total instruction observations | 70,679 | 248,522 |

The extra stage costs **816 image bytes** and **177,843 observed
instructions**. The final 990 instruction addresses and all 96 app
reads match exactly on both fills. Instruction counts are not cycle
counts, elapsed time, or a lower bound on the remaining watchdog margin.
The direct path remains smaller for this particular task.

Adding the [relay](relay.json) and [passive app](direct-inherited.json)
executable ranges **once each** gives 2,076 bytes: 1,744 lowered Blood
roots, 48 glue, 92 assembly and 192 alignment. This is a C-runtime-free
pair, not a claim of 100% Blood, a count of all physical flash, or a
language breakdown of the vendor ROM.

### Separate blank-input controls

[Four separate runs](../../tests/rom_blank.py) supply all-zero or all-one
input from reset on both RAM fills. The original ROM reads three words,
reports `invalid header` to both modeled consoles and requests another
WAKE. The observer stops at that request. No payload is copied or entered
before the cut. This does not prove a bounded retry policy, recovery mode
or rejection of every invalid image.
