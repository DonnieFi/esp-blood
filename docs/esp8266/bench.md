# ESP8266 bench: stopped before the Blood payload download

**M2 · 29 December 2026 · incomplete.** The ESP8266EX answered the ROM
loader and we verified two complete flash backups. A host check stopped
the run **before** sending the [M1 Blood payload](payload.md).
No flash erase or program operation was sent. This is not evidence of
Blood execution, watchdog stability or an LED blink on silicon.

## What we measured

- We selected one CH340 USB serial adapter by its physical path. Both
  ROM connections returned the same chip ID, ESP8266 ROM magic, 26 MHz
  crystal estimate and UART divider. Chip ID and local port stay private.
- esptool 5.7.0 detected **4 MiB** of flash. The JEDEC capacity byte was
  `0x16`, which [esptool maps to 4 MB](https://github.com/espressif/esptool/blob/9873d4ea12a887fdbe9e769b43c5a121401ba3c4/esptool/cmds.py#L82-L90)
  (4,194,304 bytes). Two independent reads of the full address range,
  from offset zero through `0x3fffff` inclusive, each returned 4,194,304
  bytes. Both passed esptool's transport digest, byte comparison and
  SHA-256 comparison. The backups and their digests stay private.
  The initial verification wrapper failed on a checksum command:
  its POSIX shell passed a literal brace glob. The unchanged checks
  passed in Bash, and explicit filenames gave the same result. Neither
  check required another device read.
- The stock esptool RAM reader executed for the backups (11,516 bytes
  of text and 932 of data, not a peak memory measurement). A second
  external reset returned to ROM before the proposed application
  handoff. The reader isn't linked into M1.
- A previous build used the `nodemcuv2` profile, which maps
  [D4 to GPIO2](https://github.com/esp8266/Arduino/blob/3.1.2/variants/nodemcu/pins_arduino.h#L34-L44).
  Its image was not an exact match for the installed application.
  The USB bridge and chip ID don't identify PCB wiring. No electrical
  or visual LED observation was made in this test.

## What stopped the run

For each connection we captured the reset log at **74880 baud**,
then synchronized with the ROM at **115200 baud** without another reset.
Each reset log was 51 bytes. In escaped form, in order:

```text
\r\n ets Jan  8 2013,rst cause:2, boot mode:(1,6)\r\n\r\n
\r\n ets Jan  8 2013,rst cause:2, boot mode:(1,7)\r\n\r\n
```

| 74880-baud capture | SHA-256 over the original 51 bytes |
|---|---|
| Before backups | `58633c5120389bc2c4b513ba1118490702bbbc71df3b9d8aaee2368a9e27d3cf` |
| Before proposed application | `07b0909bec6bb07666d41519de4eab11027e0342076d8bcb20f05dbb37a20ba8` |

Only byte 45 (zero-based) differed: ASCII `6` versus `7`. The host
required the whole second log to match the first. That was too strict.
[Espressif's boot-log table](https://github.com/espressif/esptool/blob/9873d4ea12a887fdbe9e769b43c5a121401ba3c4/docs/en/advanced-topics/boot-mode-selection.rst#L200-L218)
defines reset cause 2 as external reset and **the first field** (`1`) of
`boot mode:(1,x)` as UART download mode. Both identify that mode.
Neither reset is a watchdog result for the application.

The check fired before the call to `load_ram`. **Zero M1 image bytes**
were transferred. The 368-byte file, 340-byte IRAM segment and 274
instruction bytes are [offline numbers](payload.json), not measured
runtime use. The 115200-baud exchange was with the ROM and the backup
reader only. There is no application banner, heartbeat, PONG or
GPIO readback to report.

## Outstanding gate

No automatic retry. A new authorized attempt must retain chip identity,
backup verification, the exact M1 image digest and rejection of
non-download boots. An upload acknowledgement alone would not suffice:
check actual application UART, alternating pad samples, challenge replies
and reset-free operation. A human or optical witness must confirm the LED
separately. No live-device tool, private flash image or firmware binary
is published here.
