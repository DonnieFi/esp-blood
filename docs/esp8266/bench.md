# ESP8266 bench: stopped before RAM download

**M2 · 29 December 2026 · incomplete.** The ESP8266EX answered the ROM
loader and we verified two complete flash backups. A host check stopped
the run **before** sending the [M1 Blood payload](payload.md).
No flash erase or program operation was sent. This is not evidence of
Blood execution, watchdog stability or an LED blink on silicon.

## What we measured

- One CH340 USB serial connection, selected by physical path. The same
  chip ID, ESP8266 ROM magic, 26 MHz crystal estimate and UART divider
  were read on both connections. Chip ID and local port stay private.
- esptool 5.7.0 detected **4 MiB** of SPI NOR. Two separate full-range
  reads, from offset zero through `0x3fffff`, each returned 4,194,304
  bytes. Both passed esptool's transport digest, byte comparison and
  SHA-256 comparison. The backups and their digests stay private.
  An extra host checksum command initially passed a literal brace glob
  to a POSIX shell. Verification on the files passed with explicit
  filenames and in Bash; no third device read was performed.
- The stock esptool RAM reader executed for the backups (11,516 bytes
  of text and 932 of data, not a peak memory measurement). A second
  external reset returned to ROM before the proposed application
  handoff. The reader isn't linked into M1.
- The earlier board profile maps D4 to GPIO2, with an LED option on
  GPIO2. The USB bridge and chip ID don't identify PCB wiring. No
  electrical or visual LED observation was made in this test.

## What stopped the run

For each connection we captured the reset log at **74880 baud**,
then synchronized with the ROM at **115200 baud** without another reset.
Each reset log was 51 bytes. In escaped form, in order:

```text
\r\n ets Jan  8 2013,rst cause:2, boot mode:(1,6)\r\n\r\n
\r\n ets Jan  8 2013,rst cause:2, boot mode:(1,7)\r\n\r\n
```

| 74880-baud capture | SHA-256 |
|---|---|
| Before backups | `58633c5120389bc2c4b513ba1118490702bbbc71df3b9d8aaee2368a9e27d3cf` |
| Before proposed application | `07b0909bec6bb07666d41519de4eab11027e0342076d8bcb20f05dbb37a20ba8` |

Only byte 45 (zero-based) differed: ASCII `6` versus `7`. The controller
required the entire second line to equal the first. That was too strict.
[Espressif's boot-log table](https://github.com/espressif/esptool/blob/9873d4ea12a887fdbe9e769b43c5a121401ba3c4/docs/en/advanced-topics/boot-mode-selection.rst#L200-L218)
defines reset cause 2 as external reset and **the first field** of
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
