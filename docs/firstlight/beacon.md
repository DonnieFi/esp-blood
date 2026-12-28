# First Light · one-shot reset flag

**Simulation only.** The [passive probe](inherited.md) can distinguish
two inputs that give the same ROM banner, but reports only in a CPU
register. This separate [Blood program](../../firmware/supervised/probes/beacon.blood)
asks whether we could expose that difference in six bytes. It is not
the board-tested USB preflight and does not authorize an LED run.

## Reproduce the full experiment

Use the [standalone tool versions](README.md#reproduce-it), esptool
5.7.0, Node.js 24+, `@anomaly/tear` 0.4.0, the
[unmodified ESP32-C6 rev0 ROM reference](rom.md), and a fresh lowercase
alphanumeric tag. No device is needed. The command builds each stage
twice, checks the ledgers and runs the isolated, joined, interruption
and property checks below.

```sh
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
bash tooling/check-beacon.sh marker1 "$BE" "$ROM_ELF"
```

## Application in isolation

Use the [pinned tools](README.md#reproduce-it) and a fresh tag:

```sh
python3 -B tooling/build_beacon.py obs1 --build "$BE" --check
python3 -B tests/beacon_rv32.py .local/supervised-beacon-obs1/supervised.elf
```

Two independent build directories matched at optimized IR, object,
link map, ELF, disassembly, manifest and [ledger](beacon.json). The
executable span is 782 bytes: 526 from Blood roots, 28 glue, 52
handwritten assembly and 176 alignment. No C runtime, vendor objects
or unattributed executable bytes in this image. REA independently
identified the same little-endian RV32 ELF and digest. None of this
counts the immutable ROM as our code.

The polling entry masks CPU interrupts and verifies its own trap vector
before using the stack. It refuses a pending or enabled interrupt
profile (70) or a reset cause other than 1 (71). This is an observation,
not a claim about the actual reset mechanism. Only the low six bits of
`LP_CLKRST_RESET_CAUSE` are used. Bit 5, `CORE0_RESET_FLAG`, chooses
`FL1:0` or `FL1:1`, followed by a single LF. The flag is not cleared.

* 72: output precondition failed before any byte. No TX writes.
* 73: stop after 1–6 bytes, without requesting a flush. The FIFO may
  contain a fragment; **no retry** or promise of automatic cleanup.
* 74 / 75: six byte writes, then a single `WR_DONE` request for flag
  0 / 1. This means **submitted**, not read by a host.

The [RV32 tests](../../tests/beacon_rv32.py) match every MMIO operation
and the stop code. Of 974 runs, 164 refused the CPU or interrupt
profile, 62 the reset cause, 108 the initial USB conditions and 636 a
later check. These include stale/advanced cursors: six writes with a
cursor of five do not trigger a flush. Four submitted the intended
record. The [Tear property](../../tests/beacon.tear.test.mjs) mixes
unrelated bits with faults at every prefix, including before flush.
With `TEAR_ROOT` set as in the [relay instructions](relay.md), run
`FIRSTLIGHT_BEACON_ELF=.local/supervised-beacon-obs1/supervised.elf node --test tests/beacon.tear.test.mjs`.
The longest observed
path hit 604 instruction hooks before the park stop; observed
stack use reached 44 bytes. Neither is a silicon time bound.

## What the model must supply

The source uses the ESP-IDF v5.5.7 ESP32-C6 register definitions in
`soc/lp_clkrst_reg.h`, `soc/pcr_reg.h` and `soc/usb_serial_jtag_reg.h`.
Before each data write **and** the final flush request it requires the
modeled PCR USB device profile (low two bits 01), zero USB interrupt
enables, an exact low 16-bit CDC IN EP1 status and TX room. Initial
raw IN-empty must also be set. RX availability is ignored; the app
never reads RX data. It does not reconfigure the clock, acknowledge
interrupts, change pins or access the watchdog.

**Assumptions, not specifications:** the previous owner has finished,
the FIFO is drained, there is no other writer, and MMIO completes.
The profile assumes the CDC IN state stays 1, the read cursor is 0
and the write cursor advances visibly by one for each byte until
flush. The PCR reset field description is ambiguous; we test a bit
pattern, not a physical reset guarantee. Neither flag value certifies
that the passive probe would accept its other inputs. The register definitions alone do not establish this behavior.
A latched empty interrupt and `DATA_FREE` cannot prove ownership. A
change after a check can go undetected. A blocked load can still hang;
an inherited watchdog may still reset the chip.

[Physical decision: NO-GO](boot-review.md). No USB device, radio,
flash or live network is used here.

## Separate fixed loader

The [builder](../../tooling/build_beacon_relay.py) first replays the app
ledger and checks the reviewed ELF, segment shape, and padded bytes. It
stages a second copy of the [passive relay](relay.md) sources, changing
only the fixed length, span, CRC and comments. Nothing on the target
chooses the address or bounds. The original linker script, reset
policy, relocation replay, control-flow checks and passive sources are
unchanged. Only the fresh build directory name is normalized after
checking every compiler input. The [second ledger](beacon-relay.json)
also binds the template, generated package, builder and app identity.

The two different ELFs happen to have equal executable lengths. Both
reproduced in fresh directories and REA identified each as RV32 LE.
There is no C runtime, vendor archive or unknown code in either RX span.

| Linked executable bytes | Blood roots | Glue | Assembly | Alignment | RX |
| --- | ---: | ---: | ---: | ---: | ---: |
| Loader | 550 | 20 | 40 | 172 | 782 |
| One-shot report | 526 | 28 | 52 | 176 | 782 |
| Combined | 1,076 | 48 | 92 | 348 | 1,564 |

Continuing with the same tag as above:

```sh
python3 -B tooling/build_beacon_relay.py obs1 --build "$BE" --check
python3 -B tests/beacon_evidence.py obs1
stage=.local/beacon-relay-obs1/loader/relay.elf
app=.local/supervised-beacon-obs1/supervised.elf
python3 -B tests/beacon_stage.py "$stage" "$app"
python3 -B tests/beacon_capsule.py "$stage" "$app"
```

* The [evidence tests](../../tests/beacon_evidence.py) reject three
  wrong pairs, three missing compiler inputs and four altered records.
  A separate [reader](../../tests/beacon_capsule.py) checks the
  1,680-byte in-memory C6 envelope: padded relay at `0x40820000`,
  32-byte descriptor and padded payload at `0x40821000`. It refused
  one mutation per byte position and two length changes. These are
  **host checks**, not proof of ROM or firmware behavior.
* On two RAM fills, the [RV32 witness](../../tests/beacon_stage.py)
  observed 998 non-stack word accesses including 196 writes to low
  SRAM and a real `fence.i` and call to `0x40800000`. It saw 44 bytes
  of relay stack. CRC-32 covers 784 bytes including two required
  zeros; it detects accidental damage, not authenticity.
* The **compiled loader** refused 272 initial layout faults, 196
  pre-copy CRC faults, 392 comparison faults, 196 second CRC faults
  and 272 final layout faults. Four supplied trap paths ran. Two
  further late changes were caught only by the observer. The relay
  still assumes exclusive SRAM and a working trap and stack. Its
  parked outcomes are not recovery guarantees.

## From the original C6 ROM

Use the [same local ROM reference](rom.md) and the two built files above:

```sh
python3 -B tests/rom_beacon.py "$ROM_ELF" "$stage" "$app"
python3 -B tests/beacon_cuts.py "$ROM_ELF" "$stage" "$app"
```

The [joined test](../../tests/rom_beacon.py) starts at ROM reset. It
checks every flash fetch, SRAM copy and reread, ordered loader events
and both transfers on the **same RV32 CPU**. The host supplies the ROM
ELF and simulated peripherals, not a jump into Blood. The inherited
RTC configuration remains `0x13214`. The application runs only the
six-byte diagnostic, never the LED policy.

| Same application | Direct | With Blood relay |
| --- | ---: | ---: |
| In-memory C6 envelope | 864 B | 1,680 B |
| Modeled flash reads | 223 | 427 |
| Steps before first Blood instruction | 67,057 | 80,414 |
| Steps in relay | 0 | 99,590 |
| Steps from app entry through return | 604 | 604 |
| Total observed steps | 67,661 | 180,608 |

The relay costs 816 extra envelope bytes and 112,947 observed steps.
**Not cycles or wall time.** The last 604 instruction addresses match
exactly for both flags on both RAM fills. The last sampled instruction
is the return at `0x40800110`; the stop hook at `0x40800028` prevents
the park instruction from being counted. The unmodified ROM issued
the same eight packets in the relayed flag pair. Only the Blood
application distinguishes the inputs on the modeled console.

The [console model](../../tests/beacon_console.py) follows all 202 ROM
bytes in packets of 26, 19, 50, 12, 23, 27, 27 and 18 bytes. Each
earlier packet is consumed by a scripted reader before the next
ready sample. The final packet requires a separate handoff assumption.
No host receipt of the app packet is modeled.

The joined suite pins 80 reset-origin runs: four successful direct
and four successful relayed controls, plus the following failures.

* **Firmware:** 52 exact console refusal prefixes (24 before the first
  byte, 28 after a prefix), including the final
  ROM packet still pending, a lost ROM flush with 18 stale bytes but
  available room, a stale cursor before app flush and a busy endpoint
  at each of the seven write positions. Ten injected relay failures
  reached no app instruction.
* **Blind spots:** four runs lost the app's final strobe yet still
  reported submission. A false-ready endpoint and unknown ownership
  reached an attempted write on both fills. Only the external observer
  stopped these four attempts. Two late SRAM faults were likewise
  observer-only. This is **not safe console takeover on silicon**.
* **Separate from the 80 runs:** [fourteen injected store traps](../../tests/beacon_cuts.py)
  reached the compiled stackless handler without a later write. A
  prefix can remain. Two separate cuts after the flush instruction
  observed a pending packet without an application return. These are
  supplied traps and observation cuts, not hardware reset tests.

The direct control has one fewer ROM packet. Its trace, the relayed
trace and the original write-free experiment remain independently
pinned. This does not establish USB enumeration, watchdog margin,
reset recovery or permission to replace the installed loader.
