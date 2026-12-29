# Blood on the ESP8266 · Xtensa LX106

The [RAM demo](bench.md) needed a fresh download after every reset. The
[368-byte flash image](flash.md) boots without one. After we unplugged
USB and plugged it back in, the blue LED [started blinking again](flash.md#usb-power-cycle).

## What went back upstream

One surprise had nothing to do with the board. A host-side C test
reported `4294967295` where we expected `-1`. It happened before Blood
ran. You can reproduce that problem without owning an ESP8266.

Here is what we submitted while working on the port:

| Project | Contribution |
| --- | --- |
| [Blood #12012](https://github.com/anomalyco/blood/issues/12012) | Proposed freestanding LLVM IR for the LX106’s `call0` ABI so projects like this one could target the chip directly. |
| [REA #26262](https://github.com/morluto/rea/pull/26262) | Extended our RISC-V pull request with a test and guide for identifying a static Xtensa ELF even when it has no dynamic exports. |
| [Blood Anything #107](https://github.com/vincentkoc/blood-anything/pull/107) | Preserved the original C declarations in the test driver so a signed 32-bit `-1` stays negative. |
| [Tear #495](https://github.com/anomalyco/tear/pull/495) | Kept Node’s `-r` preload in replay commands so a failing test gets the same setup on the second run. |

## Milestones

The ESP8266 build uses **Blood 0.0.26**. The ESP32-C6 build is separate.
Each milestone has its own branch. The compiler probe below is not firmware.

| Epic | Branch | Evidence |
|---|---|---|
| M0 · Compiler (`lx106-0hv`) | `esp8266/m0-feasibility` | [Compiler check](https://github.com/DonnieFi/esp-blood/commit/090e3dab694714335e5e9958fb997dba8ecc4714): linked one function offline. |
| M1 · Payload (`lx106-dgg`) | `esp8266/m1-payload` | [Two identical RAM images](payload.md), decoder checks and replay. [Commit](https://github.com/DonnieFi/esp-blood/commit/cbf12304f823b98bd8f84ad465dc8936d1e6a762). |
| M2 · Bench (`lx106-q8c`) | `esp8266/m2-bench` | [Physical RAM run](bench.md): UART and GPIO2 readback verified. The operator saw the blue LED blink. |
| M3 · Flash (`lx106-b1j`) | `esp8266/m3-flash-boot` | [Direct ROM boot](flash.md): 368 bytes, two recorded resets. The LED resumed blinking after a [USB power cycle](flash.md#usb-power-cycle). |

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
