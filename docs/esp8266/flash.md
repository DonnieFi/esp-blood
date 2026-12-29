# Direct flash boot on the ESP8266EX

**M3 · offline candidate.** One 368-byte ESP8266 v1 file for offset zero.
The factory ROM can copy its only segment into IRAM and jump straight
to the [Blood entry](../../firmware/lx106/main.blood). No application
loader, flash mapping, partition table, SDK, Arduino, RTOS or radio code.
This is not the ESP32-C6 layout and not an ESP32-C6 binary.

[Image ledger](flash.json) · [Map](pulse.map) · [Symbols](symbols.txt) · [Instruction provenance](payload.md) · [Earlier UART RAM run](bench.md)

## Rebuild offline

Use the [M1 prerequisites](payload.md#reproduce), including Blood 0.0.25,
Espressif LLVM, GNU LX106 tools, esptool 5.7.0 and the pinned interpreter.
From the repository root, choose a fresh directory:

```sh
sh tests/lx106/flash.sh .local/m3
sha256sum .local/m3/a/flash/pulse.flash.bin .local/m3/b/flash/pulse.flash.bin
```

The script has no serial or flash-write step. It does two clean builds,
checks both against M1, compares the flash files, and replays their
shared IRAM payload with mock peripherals. It rejects every single-bit
flip in the file, the original RAM header, truncation, an extra byte and
a two-byte change that preserves the XOR checksum.

[The packer](../../tooling/pack_lx106.py) checks the ELF and RAM image
against [M1](payload.json) before invoking the equivalent of:

```sh
esptool --chip esp8266 elf2image --version 1 --flash-mode dio \
  --flash-size 4MB --flash-freq 40m --output flash- pulse.elf
```

Only the two SPI parameter bytes differ. At zero-based offsets 2 and 3,
`00 20` (the RAM packer's unused QIO / 1 MiB defaults) become `02 40`
(DIO / 4 MiB / 40 MHz). These match the previous boot image's parameters;
the frequency is a **header setting**, not a measurement. No instruction
patch or C shim. The flash file SHA-256 is
`27efcc9ea5c3f7632b3470875cadc216c9e8fff95f3283b4805f37f9df1a8df4`.

| Boundary | Bytes | Accounting |
|---|---:|---|
| Blood function at `0x40100040` | 274 | 211 ordinary LLVM selections + 12 target selections + 51 barriers |
| IRAM at `0x40100000` | 340 | 64 literal bytes + function + 2 linker fill |
| Flash image at `0x0` | 368 | 8 header + 8 segment header + 340 loaded + 11 zero pad + 1 checksum |
| Sector zero | 4,096 | Image + 3,728 bytes of erased value `ff` |

The 340 bytes in IRAM are a **copy** of bytes 16–355 in the file.
Don't add them to the stored size. The payload has no static DRAM,
stack frame, heap, linked C/assembly startup or ROM calls. This excludes
the immutable ROM, programming tools and their temporary RAM use. The
ESP8266 ROM's XOR (`0xc9`) covers the segment, **not** the header.

## Independent inspection

With REA 7.2.0, name the format explicitly. The E9 magic alone doesn't
distinguish ESP8266 from the ESP32 family.

```sh
rea inspect-artifact .local/m3/a/flash/pulse.flash.bin --target-format esp8266-image --json
rea inspect-native-exports .local/m3/a/pulse.elf --json
```

REA reported one 340-byte segment at `0x40100000`, entry `0x40100040`,
valid checksum at byte 367, no trailing bytes, and the same image and
segment SHA-256 values as the ledger. The ELF export report identified
32-bit little-endian Xtensa with no dynamic symbols. REA deliberately
[leaves the ESP8266 segment classification unknown](https://github.com/morluto/rea/blob/a033440ae1a4e2295d17418b6a68528acf41bed9/src/domain/firmware/espImageFacts.ts#L153-L154).
These are static findings, not proof of execution.

## Installation boundary

**Sector zero replaces the previous boot path.** A reset no longer
selects the old application. Leaving the other sectors intact is not a
data wipe, an A/B fallback or a power-loss-safe upgrade. Keep two matching
full backups private. Verify the exact board, chip, flash ID, size,
original contents, exclusive port and an unloaded GPIO2 before any write.
Never use the RAM test image or a C6 offset. No general-purpose installer
is included.

The program does not set UART0's divider. The RAM run inherited 115200
from serial sync. For a direct boot on this 26 MHz board, listen at
[the ROM's 74880 baud](https://github.com/espressif/esptool/blob/9873d4ea12a887fdbe9e769b43c5a121401ba3c4/docs/en/advanced-topics/boot-mode-selection.rst#L178-L225).
Require a normal flash boot log, correct load address, length and checksum,
then the application banner and alternation **before** sending challenges.
The elapsed-time loop is in counter ticks, not a portable clock setting.
