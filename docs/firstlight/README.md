# First Light · RV32, offline only

**Can Blood react to a button and program two LEDs without linking a C runtime?**
Yes in this SRAM simulation. We have not demonstrated physical boot or light
output for this executable. This is not the USB preflight, the OpenClaw node
or a flash image.

## Reproduce it

Tested on Linux with Blood 0.0.25, LLVM/LLD 19.1.7 with RISC-V support,
Python 3.13, Unicorn 2.1.4 and pyelftools 0.32. Put the tools on PATH. Set
`BE` to a local [blood-esp checkout at 39098ca5](https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06).
Run in Bash from the repository root, with a fresh output name:

```sh
set -euo pipefail
name=firstlight
python3 tooling/build-firstlight.py "$BE" --name "$name"
out=".local/$name"
python3 tests/timed_rv32.py "$out/firstlight.elf" > "$out/simulation.json"
python3 tests/debounce_rv32.py "$out/firstlight.elf"
for artifact in symbols.txt provenance.json simulation.json; do
    cmp "$out/$artifact" "docs/firstlight/$artifact"
done
sed 's/[[:blank:]]*$//' "$out/firstlight.map" | cmp - docs/firstlight/firstlight.map
```

For another run change the name to `firstlight-repeat`. Existing build
directories are never reused. The checked-in map omits trailing whitespace;
the provenance hash covers LLD's raw map. Toolchain changes may affect the
reports. Investigate differences before accepting a new baseline.

## What runs

The [Blood program](../../firmware/firstlight/main.blood) sends an initial clear.
A stable release arms GPIO9. A subsequent stable low requests pixel 0 RGB `0c0401` and pixel 1 RGB `01040c`.
Holding the input steady does not retransmit. Release requests a clear.
The Blue Eyes EC20 register and timing choices follow the
[reference node driver](https://github.com/DonnieFi/openclaw-esp-blood/blob/80265a22a4350fa761125abe633f59639c2b9d52/blood-node/led/lamps.blood),
not its C runtime or delay helpers.

The [builder](../../tooling/build-firstlight.py) calls the Blood frontend,
then uses nskier’s pinned IR retargeter and generated entry wrapper. Only
numbered application shards and that wrapper enter LLVM optimization.
The host startup and runtime, stock boot code, C intrinsics and vendor
libraries are not linked. The [assembly](../../firmware/firstlight-abi/entry.s)
sets the stack, calls the wrapper, parks on return and implements two
32-bit register access routines. The [linker script](../../firmware/firstlight-abi/ram.ld)
reserves a separate 16 KiB writable stack. No ROM services are linked.

| Executable code in this build | Bytes |
|---|---:|
| Eleven Blood functions | 1,762 |
| Generated `esp_app_main` wrapper | 22 |
| Assembly startup, park and register access | 28 |
| **Total .text** | **1,812** |

These counts describe code, not ELF file length or stack space. No linked C
runtime does not mean 100% Blood. Two fresh output directories yielded the
same ELF SHA-256: `4a71be52cf295df9dd4a0110f8c00335199def43b39a41e2f8dae9a5f43ea705`.

[Link map](firstlight.map) · [Symbols](symbols.txt) · [Build inputs and hashes](provenance.json) · [Simulated traces](simulation.json)

## What was checked

The [timed receiver](../../tests/timed_rv32.py) reuses the original RV32
loader, register checks and independent GRB decoder. Unicorn runs the ELF.
The fixture supplies GPIO9 and peripheral responses, including a running
16 MHz SYSTIMER unit 0 and 80 MHz RMT source. Time advances at snapshots;
the results are **not** optical measurements or CPU cycle counts.

- Hold low for at least 280 µs before the first transfer and recovery.
  Require 20 ms of matching GPIO9 samples to arm, press or release. Start
  at the first matching sample, never at TX completion. A gap over 20 ms
  restarts the window. A button held at startup must be released first.
  A held press does not repeat.
- A frame including reset needs at most 342.4 µs at the assumed rate. Allow
  1,000 µs from just before TX start through observation of completion.
  TX error takes priority. Completion at the deadline counts; a late
  acknowledgement or missing completion does not.
- Bound each snapshot to 64 VALID reads. Reject 256 unchanged readings or
  an ambiguous delta (at least half a low-word period). This assumes no
  unobserved full wrap between snapshots.
- After a TX fault, stop, wait low and attempt **one** clear, never another
  colour. Park with return code 1 for an acknowledged recovery or 2 for
  unknown output. An invalid clock also parks with 2, aborting an active TX.
  An acknowledgement cannot prove that both physical LEDs are dark.

Nine scenarios cover held/bouncing input, the deadline before, at and after
low-word wrap, timeout, simultaneous error and completion, failed recovery,
a stalled clock and missing VALID. The [original poll-count baseline](https://github.com/DonnieFi/esp-blood/tree/cfd3bee3d26163cb8ce2214840e9d8d2ddab9e17/docs/firstlight)
retains its own ELF hash, nine scenarios and eight negative controls. Its
untimed ELF is rejected by this receiver for a missing start timestamp.

Six [gap and clock cases](../../tests/debounce_rv32.py) also check the
first sample after TX, a missed sample window, long press and release
gaps, stalled time and an ambiguous half-range jump. The [previous timed
ELF](https://github.com/DonnieFi/esp-blood/tree/bf7b8eb1029a0af82d5925f99c1ce0d071d3cc0f/docs/firstlight)
could arm on one late release sample and issue an extra frame. This build
retains the original nine traces and rejects that premature press.

## Before hardware

**Do not flash this ELF.** See the [boot and recovery review](boot-review.md). The fixture reads RMT RAM on TX start and supplies
status. It does not transmit. Validate clock and reset state, electrical timing,
trap and watchdog handling, the boot image layout, a fresh private backup and
app-only rollback with the operator present before considering a board trial.
No radio, flash writes, pairing or networking are included.
