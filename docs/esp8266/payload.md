# Blood on the ESP8266: 340 bytes in IRAM

**M1 · offline.** The ROM download image is 368 bytes. It has one
segment and enters the Blood function directly at `0x40100040`. No
reset vector, C entry point, assembly file, SDK, RTOS, Wi-Fi code, heap
or flash layout. This is **not** a cold-boot image. It needs the ESP8266
ROM downloader to set up the chip, UART0 and handoff. Reset loses this
download. See the [RAM bench](bench.md) and the distinct
[flash image](flash.md) for hardware results.

[Blood source](../../firmware/lx106/main.blood) · [Blood target pass](../../tooling/lx106target/main.blood) · [linker script](../../firmware/lx106/ram.ld) · [map](pulse.map) · [symbols](symbols.txt) · [ledger](payload.json)

## Reproduce

M1 used Blood 0.0.25. This branch rebuilds both the selector and payload
with 0.0.26. Compare the [original ledger](https://github.com/DonnieFi/esp-blood/blob/cbf12304f823b98bd8f84ad465dc8936d1e6a762/docs/esp8266/payload.json)
with [this one](payload.json): the compiler ID is now recorded and the
pre-optimization `target.ll` changed from 14,815 to 14,641 bytes. All
listed files from `small.ll` onward are byte-identical. `flash_written`
refers to this offline RAM build, not the M3 bench.

Use the [M0 environment](README.md#reproduce-without-hardware), with
`esptool` 5.7.0 on PATH, Python 3.13 with `pyelftools` 0.32, and host GCC
(tested 14.2.0). For offline replay, point `XEMU` at
[digitake/esp8266-emulator at c4c840d5](https://github.com/digitake/esp8266-emulator/tree/c4c840d59b6081c01cab56c6079fc089243c294d).
Only three unmodified host source files are needed: `src/cpu.c`,
`src/emu.h`, `src/chip_profile.h`. The test checks all three hashes
before compiling. No SDK or ROM dump is needed.

From the repository root, with a **new** directory:

```sh
set -eu
sh tests/lx106/offline.sh .local/lx106
cd .local/lx106/a
sha256sum pulse.o pulse.elf pulse.raw.map pulse.ram.bin
xtensa-lx106-elf-nm -S -n pulse.elf
xtensa-lx106-elf-readelf -lWSr pulse.elf
xtensa-lx106-elf-objdump -d --start-address=0x40100040 --stop-address=0x40100152 pulse.elf
"$ESP_LLVM/llvm-objdump" --mcpu=esp8266 -d --start-address=0x40100040 --stop-address=0x40100152 pulse.elf
```

[offline.sh](../../tests/lx106/offline.sh) runs
`python3 tooling/build_lx106.py` twice in new output directories, checks
both against the published ledger, map and symbols, and compares all
12 outputs listed in the test, including IR, machine IR, disassembly and
the full GNU map. The [published map](pulse.map) strips trailing
whitespace from `pulse.raw.map`. No raw device capture or firmware
binary is checked in.

| Artifact | Bytes | SHA-256 in both builds |
|---|---:|---|
| `pulse.o` | 1,128 | `6d19447b45d1d7caa479f3ec364f20243524d167bf29a9f56389bee4ab07e5df` |
| `pulse.elf` | 4,848 | `405c3b2793e83114610fa6968a0951bec8c943cfbc167692721f92af55dc924e` |
| `pulse.raw.map` | 924 | `c861631ac60d60f89cfc82d51f66f743fc0e04a2527b674da0cbb75088cf6938` |
| `pulse.ram.bin` | 368 | `def832018c99e6f232d73a092e7a506461a5209bba94966512f6097d958f31cc` |

## What executes

The [builder](../../tooling/build_lx106.py) builds the *host* selector
with `blood build lxtarget.main --release`. In `firmware/lx106` it runs
`blood build pulse.main --release --emit ir --target wasm32-unknown-unknown`.
Only the single numbered user shard goes forward.

1. The host Blood pass changes the target headers, drops Wasm features,
   exposes the root, inlines the pointer helpers and marks the two
   underlying word operations volatile **before** optimization. It is
   specialized to this program, not a general ABI conversion.
2. LLVM 19 `opt -passes='verify,always-inline,default<Oz>,globaldce,verify'`
   leaves a single non-returning function. There are 6 volatile loads,
   11 volatile stores and four calls to compiler markers.
3. Espressif `llc -march=xtensa -mcpu=esp8266 -mattr=-windowed -O2
   -verify-machineinstrs` stops after `finalize-isel`. Generic
   `llvm.readcyclecounter` did not give a real counter read in this
   toolchain. The second Blood pass recognizes the exact call0 sequences
   by their literal-table symbols, not occurrence order. It selects one
   `RSIL 15` and three `RSR CCOUNT` operations. `IMPLICIT_DEF` on the
   hardware source emits no bytes. It compacts the remaining pool IDs
   for MIR reload and marks the entry naked, without calls or a frame.
4. The same `llc` resumes after `finalize-isel` for register allocation
   and encoding. GNU LX106 ld links just `pulse.o` without relaxation,
   undefined symbols or orphan allocations. No binary patching. The
   23 literal loads use all 16 words. All branches land on decoded
   instructions, and no instruction uses stack register `a1`.
5. GNU LX106 objdump and vendor llvm-objdump (specify the CPU) agree on
   addresses and opcodes for all 100 instructions. Don't disassemble
   the pool or fill. `esptool --chip esp8266 elf2image --version 1
   --output ram- pulse.elf` packages the ELF. The builder checks every
   image byte, including the E9 header, one segment, alignment and XOR
   checksum `0xc9`. The header's default flash parameters are **not** a
   measurement of the device. Do not write this RAM test to flash.

## Byte accounting

The sole function is
`blood$pulse_pulse.main$e4ca803696a44241ff3bff3e7fca66c6`.
The instruction categories below are disjoint. A symbol is not proof
that every byte originated in portable language semantics.

| Owner / range | Bytes | Meaning |
|---|---:|---|
| Blood root, ordinary LLVM selection | 211 | Operations, branches, literal loads and volatile MMIO accesses |
| Target-specific selection in Blood | 12 | 3 bytes for interrupt masking and 9 for cycle-counter reads |
| LLVM ordering | 51 | 17 × 3-byte `memw`, one before each MMIO access site |
| **Function** `[0x40100040,0x40100152)` | **274** | **Sum of the three rows above** |
| Compiler literal pool `[0x40100000,0x40100040)` | 64 | Addresses, masks, timings and UART words |
| Linker fill `[0x40100152,0x40100154)` | 2 | Zero padding, not code |
| **Loaded IRAM** | **340** | **274 + 64 + 2** of 32 KiB |
| E9 framing, not loaded | 28 | 8 file header + 8 segment header + 11 padding + 1 checksum |
| **File** | **368** | **340 + 28** |

Application static DRAM, stack frame, heap, linked C/assembly startup,
linked ROM stubs, application ROM calls and flash storage: **0 bytes**
each. This does not count resources used by the ROM, downloader or
host tools. The boot path is not “100% Blood”.

## UART, GPIO and watchdog contract

- The ROM's UART0 configuration is inherited. Wait 6,000,000 cycles
  for the download reply, then send `BLOOD\n`. Each 26,000,000 cycles
  sample **GPIO_IN bit 2 before toggling**, emit `H1\n` or `H0\n` for
  that previous level, and feed the hardware watchdog. Use wrapping
  32-bit elapsed time; do not infer milliseconds without a clock.
- Preload high with output disabled, select GPIO2 push-pull, preserve
  pulls, enable and toggle using only bit 2 of the set/clear aliases.
  High is off *if* this board has an active-low LED there. Pad readback
  cannot show that a diode is fitted or visibly blinking.
- Four consecutive bytes `PING` in the sliding receive window yield
  `PONG\n`; no newline required. When TX occupancy is at least 64,
  drop a whole message instead of blocking watchdog service.
- Mask ordinary interrupts at entry. Write `0x73` to `0x60000914`
  immediately and after each toggle. No WDT disable, no software WDT
  or SDK scheduler. Neither its initial enable state nor real bench
  timing is proved by replay. Register references:
  [GPIO and mux](https://github.com/esp8266/Arduino/blob/3.1.2/tools/sdk/include/eagle_soc.h),
  [UART and WDT](https://github.com/esp8266/Arduino/blob/3.1.2/cores/esp8266/esp8266_peri.h).
  No Arduino sources, headers or libraries enter the payload.

The [host-only C test](../../tests/lx106/replay.c) executes the image
on an independent instruction interpreter, accelerating CCOUNT through
wrap and mocking peripherals. Normal TX is
`BLOOD\nH1\nPONG\nH0\nH1\nH0\n` for `PINX` then a split `PI` / `NG`.
A stuck-low input produces all `H0` despite output toggles. A backed-up
UART produces no TX. Each case requires four samples and five feeds.
The suite also rejects four changed compiler markers/operations and
nine damaged images. **No physical serial output is claimed here.**
