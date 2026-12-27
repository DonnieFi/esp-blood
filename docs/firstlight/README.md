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
python3 tests/firstlight_rv32.py "$out/firstlight.elf" > "$out/simulation.json"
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
A low on GPIO9 requests pixel 0 RGB `0c0401` and pixel 1 RGB `01040c`.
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
| Eight Blood functions | 1,218 |
| Generated `esp_app_main` wrapper | 20 |
| Assembly startup, park and register access | 28 |
| **Total .text** | **1,266** |

These counts describe code, not ELF file length or stack space. No linked C
runtime does not mean 100% Blood. Two fresh output directories yielded the
same ELF SHA-256: `c67c60c03a51eac5132f6de24785c2684ba2fd17fc9c9eeb69de54f6b23743a7`.

[Link map](firstlight.map) · [Symbols](symbols.txt) · [Build inputs and hashes](provenance.json) · [Simulated traces](simulation.json)

## What was checked

The [receiver](../../tests/firstlight_rv32.py) starts at the ELF entry and
executes the compiled load/store routines. It supplies GPIO and peripheral
responses, not the expected application output. It decodes GRB words on TX
start and checks the GPIO8 route, input-only GPIO9, pointer-reset commands,
clock settings and a 280 µs explicit low interval assuming an 80 MHz source.
Nine cases cover idle, held, two presses, completion on poll 1,024, timeouts
and errors. Eight negative controls must fail: wrong timing, colour, latch
or terminator; missing route, start, transmitter reset or APB pointer reset.

## Before hardware

**Do not flash this ELF.** The receiver reads RAM on TX start and synthesizes
status. It does not perform a peripheral transmission. A 48-bit frame with its
latch needs roughly 338–342 µs. The 1,024-poll guard bounds a simulation;
it is not a measured deadline. On error, the application aborts and parks.
That does not prove the LEDs went dark.

Still required: validate elapsed-time deadlines and fail-safe clear, initial low
time, button debounce, actual clock and reset states, interrupt and watchdog
policy, boot image layout, a fresh private backup and app-only rollback with
the operator present. No radio, flash writes, pairing or networking are included.
