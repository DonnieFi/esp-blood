# Blood on the ESP8266 · Xtensa LX106

**Blood Owl Flight** is the ESP8266 demo. The [Blood package](../../firmware/lx106/main.blood)
is called `pulse`. It prints `BLOOD`, reports the GPIO2 level as `H1` or
`H0` before each toggle and replies to `PING` with `PONG` over UART0.
It runs directly after the factory ROM, without the ESP32-C6’s Flight
loader or Duet network demo.

## RAM download or flash boot?

| ESP8266EX (26 MHz crystal) | [RAM download](bench.md) | [Flash boot](flash.md) |
| --- | --- | --- |
| Build output | `pulse.ram.bin` | `pulse.flash.bin` |
| Who loads the program? | Host sends the segment to the ROM downloader | Factory ROM reads it from SPI flash |
| After a reset | Needs a new download | Starts again without a host |
| UART0 on this board | 115200 baud | 74880 baud |

Both files are **368 bytes** and contain the same **340-byte segment**.
Only [two header bytes differ](flash.md#rebuild-offline). **Do not flash
the RAM image.** The [flash test](flash.md#installation-boundary) replaced
sector zero. The blue LED [resumed blinking after a USB power cycle](flash.md#usb-power-cycle).

To reproduce the build without a board, set up the [toolchain and emulator](payload.md#reproduce),
then run this from the repository root with a fresh output directory:

```sh
sh tests/lx106/flash.sh .local/m3
```

The [test](../../tests/lx106/flash.sh) builds both images twice and checks
the [map](pulse.map), [symbols](symbols.txt) and hashes for [RAM](payload.json)
and [flash](flash.json). It never opens a serial port. This repository
contains source, tests and evidence, not prebuilt images or an installer.

## What went back upstream

The [animated short](https://x.com/Donniebuilds/status/2138009669880947036)
shows the four projects we contributed to while working on the port.
Making the film led to a fifth contribution.

| Project | Contribution |
| --- | --- |
| [Blood #12012](https://github.com/anomalyco/blood/issues/12012) | Proposed freestanding LLVM IR for the LX106’s `call0` ABI so projects like this one could target the chip directly. |
| [REA #26262](https://github.com/morluto/rea/pull/26262) | Extended our RISC-V pull request with a test and guide for identifying a static Xtensa ELF even when it has no dynamic exports. |
| [Blood Anything #107](https://github.com/vincentkoc/blood-anything/pull/107) | A host test printed `4294967295` instead of `-1` before Blood even ran. Our PR preserves the signed C declaration in the test driver. |
| [Tear #495](https://github.com/anomalyco/tear/pull/495) | **Merged.** Kept Node’s `-r` preload in replay commands so a failing test gets the same setup on the second run. |
| [Bloodshot #835](https://github.com/anomalyco/bloodshot/issues/835) | Reported a false pass in strict video QA. In an 18-frame test, unpadded filenames made a 15-frame black ending look like seven frames. Numeric order caught all 15. |

## Milestones

We [installed the 0.0.25 build and reproduced it with 0.0.26](flash.md).
The [LX106 target pass](../../tooling/lx106target/main.blood) is specific to
this program, not built-in ESP8266 support in the compiler. Each milestone
has its own branch. The compiler probe below is not firmware.

| Epic | Branch | Evidence |
|---|---|---|
| M0 · Compiler (`lx106-0hv`) | [`esp8266/m0-feasibility`](https://github.com/DonnieFi/esp-blood/tree/esp8266/m0-feasibility) | [Compiler check](https://github.com/DonnieFi/esp-blood/commit/090e3dab694714335e5e9958fb997dba8ecc4714): linked one function offline. |
| M1 · Payload (`lx106-dgg`) | [`esp8266/m1-payload`](https://github.com/DonnieFi/esp-blood/tree/esp8266/m1-payload) | [Two identical RAM images](payload.md), decoder checks and replay. [Commit](https://github.com/DonnieFi/esp-blood/commit/cbf12304f823b98bd8f84ad465dc8936d1e6a762). |
| M2 · Bench (`lx106-q8c`) | [`esp8266/m2-bench`](https://github.com/DonnieFi/esp-blood/tree/esp8266/m2-bench) | [Physical RAM run](bench.md): UART and GPIO2 readback verified. The operator saw the blue LED blink. |
| M3 · Flash (`lx106-b1j`) | [`esp8266/m3-flash-boot`](https://github.com/DonnieFi/esp-blood/tree/esp8266/m3-flash-boot) | [Direct ROM boot](flash.md): 368 bytes, two recorded resets. The LED resumed blinking after a [USB power cycle](flash.md#usb-power-cycle). |

## Which compiler works?

**M0 · offline only.** [Blood 0.0.26](https://github.com/anomalyco/blood/releases/tag/v0.0.26)
(`#9278c48e`, store vintage `#33f2e756`) rejected `xtensa-esp-elf`,
`xtensa-esp-unknown-elf`, `xtensa-unknown-elf`, `xtensa-esp8266` and
`xtensa-lx106-elf` as direct targets. Its build command lists `exe`,
`dylib`, `cdylib`, `staticlib` and `ir`. Use the 32-bit Wasm **textual IR**
as input, not a Wasm binary or runtime. The original
[0.0.25 probe](https://github.com/DonnieFi/esp-blood/blob/090e3dab694714335e5e9958fb997dba8ecc4714/docs/esp8266/README.md)
and two 0.0.26 builds produced the same object, ELF and linked bytes below.
We run the reference check on the host, not on the chip.

Debian LLVM 19.1.7 here lists Xtensa, but only `generic`. Calling its
`llc -march=xtensa -mcpu=esp8266` can **exit 0 while ignoring the CPU**.
Clang 19 rejected that CPU option. Use LLVM 19 for IR optimization and
assembly to bitcode only. The [Espressif fork](https://github.com/espressif/llvm-project/blob/esp-22.1.4_20260825/llvm/include/llvm/TargetParser/XtensaTargetParser.def)
actually lists `esp8266`. It selects the little-endian, 32-bit call0 ABI,
not the ESP32 windowed ABI. Its driver has no matching ESP8266 multilib;
no multilib is needed here. Use its `llc` directly and the LX106 GNU linker.

[The probe](../../tooling/probe_lx106.py) takes just
[`fold(u32) -> u32`](../../tooling/lxprobe/main.blood) from the single
numbered user shard. It preserves the function body and symbol, exposes
the leaf at the normal machine ABI instead of internal `fastcc`, drops
its Wasm attribute group and takes the target headers from an empty
translation unit. The host entry and all other shards stay out. This
is **not** a general ABI conversion: no aggregate, runtime, pointer or
MMIO semantics are inferred. The [C6 instruction selector](../../tooling/c6target/main.blood)
is RISC-V-specific and is not used.

## Reproduce without hardware

Tested on Debian 13 x86-64, Python 3.13. On PATH put `blood`, host
`clang` and `ld.lld` for the reference check, `opt` and `llvm-as`
(all LLVM tools 19.1.7), plus GNU `xtensa-lx106-elf-{ld,nm,objdump,objcopy,readelf}`
2.44. Export `ESP_LLVM` as the Espressif **bin directory**; do not
replace the host tools with it. Key input archives:

| Input | SHA-256 |
|---|---|
| [Blood 0.0.26 Linux x86-64](https://github.com/anomalyco/blood/releases/download/v0.0.26/blood-0.0.26-linux-x86_64.tar.gz) | `48d8559540831112ae35d5699db990eec5176566eee8e3ac29505fd34e62c1e6` |
| Debian `llvm-19` 1:19.1.7-3+b1 amd64 | `0b1b7263f4f45e261099240fdbf00fc14b42b88410fd829e041bf83ea45866cb` |
| Debian `libllvm19` 1:19.1.7-3+b1 amd64 | `db0d614d61345ca710fb73e75105f1ec6e38898fa7b3aa99fa7eb7d8b0a11d57` |
| [Espressif Clang 22.1.4 Linux x86-64](https://github.com/espressif/llvm-project/releases/tag/esp-22.1.4_20260825) · `clang-esp-22.1.4_20260825-x86_64-linux-gnu.tar.xz` | `4700ed4eb331d70d2e8b0846a233b299f43f958d2ab824ce886764d8bd6eb0a1` |
| [Debian binutils-xtensa-lx106 2.44-3+6+b2](https://deb.debian.org/debian/pool/main/b/binutils-xtensa/binutils-xtensa-lx106_2.44-3+6+b2_amd64.deb) | `434f0712a0ea19f96fe09a55a3e943a4960408802e8e6031e2c162f6bbb0b235` |

Run from the repository root with **new** output directories:

```sh
set -eu
: "${ESP_LLVM:?Set ESP_LLVM to the Espressif bin directory}"
python3 tooling/probe_lx106.py .local/probe-a
python3 tooling/probe_lx106.py .local/probe-b
for f in probe.o smoke.elf smoke.map span.bin symbols.txt disassembly.txt; do
    cmp ".local/probe-a/$f" ".local/probe-b/$f"
done
cd .local/probe-a
sha256sum probe.o smoke.elf span.bin
xtensa-lx106-elf-readelf -hSWr smoke.elf
xtensa-lx106-elf-objdump -d --start-address=0x1004 --stop-address=0x1012 smoke.elf
```

The probe runs `blood build lxprobe.main --release --emit ir --target
wasm32-unknown-unknown` in the package directory. It checks that the
optimized text and its LLVM 19 bitcode give identical objects with
`llc -march=xtensa -mcpu=esp8266 -mattr=-windowed -O2 -filetype=obj`.
Linking uses only `probe.o`, `--no-relax`, the Blood symbol as entry and
an artificial text address of `0x1000`. **Do not load these outputs.**

## What the two builds produced

| File | Bytes | SHA-256 |
|---|---:|---|
| `probe.o` | 552 | `75e144c2796a9c1638475025a7fa5869046e1a2f25876e6fed8958c5e461ddc6` |
| `smoke.elf` | 4,556 | `6e26fb35fa602babe6c5cf8f9c05042c740cc85ff0a8392cf1164b806f882ad0` |
| `span.bin` (linked .text only) | 18 | `762b0785d7b8d695e900e7b214daf077a3bd99845e7f3d4fa36b4aeae1e22f21` |

`smoke.map` places a **4-byte literal** (`0x13579bdf`) at `0x1000`.
The **14 instruction bytes** from the Blood root
`blood$lxprobe_lxprobe.fold$76657a208b13c65951607b0647024ce1`
start at `0x1004`. A blind disassembly of all of .text would try to
decode the literal as instructions.

```text
1004: 418b20  srli   a8, a2, 11
1007: 308820  xor    a8, a8, a2
100a: fffd91  l32r   a9, 0x1000
100d: 302890  xor    a2, a8, a9
1010: f00d    ret.n
```

GNU LX106 objdump 2.32 and 2.44 agree with Espressif llvm-objdump.
The host vector is `0x12345678 → 0x01618b2d`. No undefined imports,
linked C, assembly startup, ROM calls or padding in that 18-byte span.
ELF headers, file alignment and symbol tables are not instructions.
There is **no firmware footprint or UART capture** for this test.

## Decision for [M1](payload.md)

Prefer the same IR path for M1. Specify hardware behavior in Blood;
make volatile access, instruction selection and any startup exception
explicit. Audit literal reach and call0 instructions in the final link.
Account for the ROM loader separately. The alternate LX106 GCC 10.3
toolchain is useful for comparison. An IR-to-C fallback would add a
translator and another compiler's ABI and optimization choices; it
would need a constrained, tested subset and a separate provenance
ledger. No such translation or custom machine-code encoder is needed
for this probe. esptool 5.7.0 supports ESP8266 RAM download; that is not
evidence of a successful boot or a visible GPIO2 blink.
