# Direct flash boot on the ESP8266EX

**29 December 2026 · M3 · physical flash boot.** A 368-byte ESP8266 v1
image at offset zero started after external reset, without a host download.
On the longer run we saw **512 alternating GPIO2 readings, 5/5 PONGs**
and no restart in **255.499 s** between the first and last heartbeat.
The factory ROM copied its only segment into IRAM and jumped straight
to the [Blood entry](../../firmware/lx106/main.blood). No application
loader, flash mapping, partition table, SDK, Arduino, RTOS or radio code.
This is not the ESP32-C6 layout and not an ESP32-C6 binary.

[Image ledger](flash.json) · [Reset captures](flash-uart.json) · [Map](pulse.map) · [Symbols](symbols.txt) · [Instruction provenance](payload.md) · [Earlier UART RAM run](bench.md)

**Which Blood version?** The one package written came from
[the reviewed 0.0.25 build](https://github.com/DonnieFi/esp-blood/commit/c9d63f165611b4037d6586c9a263d4bdbe08717d).
We then rebuilt the host selector and firmware twice with **0.0.26**.
Both new files match the first 368 bytes read back from the chip.
The optimized IR, object, ELF and loaded bytes also match the earlier
build. There was no second erase. This is a project-specific target
pass, not native ESP8266 support in the Blood distribution.

**What is Blood here?** The application and the host target pass are
written in Blood. The [instruction ledger](payload.md#byte-accounting)
distinguishes ordinary code generation, LX106-specific selections and
compiler barriers. They account for the function, not the literal pool,
linker fill, flash headers or factory ROM. This is a post-ROM firmware
demonstration, not a claim about the entire boot chain or a Wi-Fi stack.

## Rebuild offline

Use the [M1 prerequisites](payload.md#reproduce), including Blood 0.0.26,
Espressif LLVM, GNU LX106 tools, esptool 5.7.0 and the pinned interpreter.
From the repository root, choose a fresh directory:

```sh
sh tests/lx106/flash.sh .local/m3
sha256sum .local/m3/a/flash/pulse.flash.bin .local/m3/b/flash/pulse.flash.bin
```

The script has no serial or flash-write step. It does two clean builds,
checks both against the pinned ledgers, compares the flash files and
replays their shared IRAM payload with mock peripherals. It rejects every single-bit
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
rea inspect-artifact .local/m3/a/pulse.ram.bin --target-format esp8266-image --json
rea inspect-artifact .local/m3/a/flash/pulse.flash.bin --target-format esp8266-image --json
rea inspect-native-exports .local/m3/a/pulse.elf --json
```

The two images make a useful comparison: **same segment, different
boot parameters**. REA reported `(spi_mode, spi_size)` of `(0, 2)` for
RAM versus `(2, 4)` for flash. Both reports show a 340-byte segment at
`0x40100000`, entry `0x40100040`, valid XOR `0xc9` at byte 367 and no
trailing bytes. The whole-file hashes differ, but the segment hashes
match [the ledger](flash.json). A valid XOR alone would not tell us
which file we had. The ELF export report identified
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

### What changed on the bench

The board was an ESP8266EX with a 26 MHz crystal, 4 MiB SPI flash,
USB only and no external load on GPIO2. An initial read stopped because
the host progress callback took two parameters instead of three. The
command log contained **no flash program commands**. After correcting
the logger, we rechecked identity and read all 4,194,304 bytes again.
They matched both original backups before programming.

The stock esptool 5.7.0 helper ran temporarily in RAM (11,516 text and
932 data bytes). It was neither stored in the image nor used to start
the application. The write phase allowed just one `FLASH_BEGIN`
(4,096 bytes at 0), one `FLASH_DATA` (block 0) and one `FLASH_END`
(no reboot). We decoded the 4,187-byte framed host transmission
independently and matched the block to the file plus erased-value padding.

The separate sector read and the subsequent full read both matched.
4,009 byte positions differed from the original, all within sector zero.
The remaining **1,023 sectors (4,190,208 bytes)** were byte-identical.
This is logical readback, not a measurement of internal flash wear.
Original contents, device identifiers and whole-chip hashes remain private.

## Evidence after reset

The program does not set UART0's divider. The RAM run inherited 115200
from serial sync. For a direct boot on this 26 MHz board, listen at
[the ROM's 74880 baud](https://github.com/espressif/esptool/blob/9873d4ea12a887fdbe9e769b43c5a121401ba3c4/docs/en/advanced-topics/boot-mode-selection.rst#L178-L225).
We triggered two external resets with GPIO0 high, without a loader
sync or application upload. The first 119 RX bytes were identical on
both resets. Here is the start of the log with blank lines and trailing
spaces omitted. The ROM ends at `csum`; the application starts at `BLOOD`.

```text
 ets Jan  8 2013,rst cause:2, boot mode:(3,7)
load 0x40100000, len 340, room 16
tail 4
chksum 0xc9
csum 0xc9
BLOOD
H1
H0
H1
H0
PONG
```

No host TX until the banner and first two pad reports. `PINX` after
beat 2 elicited no reply. `PI` after beat 3 and `NG` after beat 4
produced the first `PONG`. We sent a full `PING` after beat 10 on both
runs. As in M2, `H1` and `H0` are GPIO2 pad samples **before** toggling,
not optical measurements. The [earlier blue LED observation](bench.md)
was during the M2 RAM run.

| Host observation at 74880 baud | Reset 1 | Reset 2 |
|---|---:|---:|
| ROM + application RX bytes | 119 + 64 | 119 + 1,567 |
| Host TX bytes, challenges only | 12 | 24 |
| GPIO2 high / low (strict alternation) | 8 / 8 | 256 / 256 |
| PONGs / complete PINGs | 2 / 2 | 5 / 5 |
| Median heartbeat gap | 499.976 ms | 499.996 ms |
| First to last heartbeat | 7.499899 s | 255.498735 s |

Reset 2 also received `PING` after beats 173, 337 and 501. All responses
arrived before the next heartbeat. The 1,567 application bytes matched
[the earlier RAM trace](uart.json) exactly, despite the baud difference:
`63c1fa5bf930dd7e806af4f5e01eae0a0d4e906843070a449457ceadbe1d569a`.
Neither recording shows a watchdog reset. This doesn't establish its
initial enable state or indefinite uptime.
The serial port was released without requesting another reset.

### USB power cycle

After the two recorded resets, the operator unplugged the board's only
power source, reconnected USB and saw the LED blinking again. The host
recorded a USB disconnect and reconnect about three seconds apart.
No new download was sent. This is a separate visual cold-start check,
not a third UART capture or a measurement of blink timing.

### Replay the evidence offline

[Measured timings and hashes](flash-uart.json) are public; the raw bench
files stay private. For a matching capture, start recording before each
external reset. Log one JSON array per line: `[ns, "rx" or "tx", hex]`
with lowercase hex and monotonic nanoseconds relative to the host start
of that reset, at RX read completion or TX write start. Stop exactly
after heartbeat 16 or 512. These are host timings, not chip timestamps.
The [checker](../../tests/lx106/flash_boot.py) validates the pinned image,
ROM prefix, event sequence in both directions, replies and cadence. It
does not read the chip or independently establish what is in flash.

```sh
set -- .local/m3/a/flash/pulse.flash.bin reset1/events.jsonl reset2/events.jsonl
python3 tests/lx106/flash_boot.py "$@" > .local/flash-uart.json
python3 tests/lx106/flash_cases.py "$@"
# Only for the original captures: new timing and read chunks change the hashes.
cmp .local/flash-uart.json docs/esp8266/flash-uart.json
```

Replaying one byte at a time preserved the observations. Three invalid
input sets and 21 mutations were rejected, including a second boot,
wrong ROM checksum, early host traffic, lost samples and extra replies.
