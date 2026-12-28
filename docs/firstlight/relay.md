# First Light · a fixed Blood SRAM relay

**An offline loader for one passive payload, not an installable ESP
bootloader.** It is a new experiment, not a change to the
[USB preflight](../../README.md#what-ran-where), ROM or existing board.
Do not install it. The [physical decision](boot-review.md) remains NO-GO.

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
