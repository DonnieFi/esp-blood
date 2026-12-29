# Blood on a physical ESP8266EX

**29 December 2026 · M2 · one application RAM download.** The board
printed `BLOOD`, returned **512 alternating GPIO2 pad readings** and
answered **five PINGs** over UART0. No restart appeared during the
capture. **The operator later saw the blue LED blink.**

This is the original RAM-only record. For the subsequent sector-zero
installation and reset tests see [M3](flash.md).

[Source](../../firmware/lx106/main.blood) · [Offline build and map](payload.md) · [Measured trace summary](uart.json) · [Offline checker](../../tests/lx106/uart.py)

## What the chip returned

The first 36 RX bytes were ROM replies. They prove receipt, not execution.
After them, the application sent 1,567 bytes at 115200 baud. Here are
its first 12 lines, with the original LF line endings:

```text
BLOOD
H1
H0
H1
H0
PONG
H1
H0
H1
H0
H1
H0
```

The host sent `PINX` after heartbeat 2 (no response), then `PI` after 3
and `NG` after 4. The resulting `PONG` is shown above. The remaining
requests were complete `PING`s after heartbeats 10, 173, 337 and 501.
Each had exactly one `PONG\n` before the next heartbeat. There was one
banner and no other output. This is an execution check, not a secret
challenge or a cryptographic attestation.

| Measurement | Observation |
|---|---|
| Banner | 120.949 ms from host MEM_END write to banner LF |
| GPIO2 pad | 256 high, 256 low, strictly alternating from high |
| First to last heartbeat | 255.498661 s across 511 intervals |
| Interval min / median / max | 496.403 / 499.995 / 503.613 ms |
| PONG latency | 2.929–3.503 ms from host write of the final fragment to reply LF |

These are host monotonic timestamps, including USB buffering. Each
heartbeat samples **GPIO_IN bit 2 before toggling**. A stuck-low pad
would give all `H0` even if the latch toggled, as in the offline test.
At 26,000,000 counter ticks per interval, 511 intervals span at least
13,286,000,000 ticks, more than three 32-bit counter periods. That
bound follows from the program, not a counter dump.

The code masks normal interrupts and writes the hardware watchdog feed
key at entry and after each toggle. There is no SDK software watchdog.
We saw no repeated banner, boot noise, gap of two median intervals or
loss of the final challenge. This bounds the reset observation to the
capture; it doesn't establish the initial watchdog configuration or
indefinite uptime.

A previous build used the `nodemcuv2` profile, which maps
[D4 to GPIO2](https://github.com/esp8266/Arduino/blob/3.1.2/variants/nodemcu/pins_arduino.h#L34-L44).
That cached build did not match the installed application exactly.
The observation doesn't establish the LED's wiring or polarity.
The roughly half-second interval above comes from UART timestamps,
not an optical measurement.

## From file to wire

The [M1 image](payload.json) was unchanged. The host decoded the
368-byte E9 file and sent **only its 340-byte IRAM segment** to
`0x40100000`, with entry at the Blood root `0x40100040`. The captured
MEM_DATA bytes match both the image segment and the ELF's only PT_LOAD.
The segment SHA-256 is
`f67cbe3ed00c06bc87479d3f204dd75de64f7d13eeb829285e59b6f89e3e5cef`.

| Boundary | Bytes | Breakdown |
|---|---:|---|
| Function | 274 | 211 ordinary LLVM-selected + 12 target-specific selections + 51 memory barriers |
| Loaded IRAM | 340 | Function + 64 literal bytes + 2 linker fill |
| File | 368 | Segment + 28 E9 framing, not sent as a file |
| Host → ROM | 431 | 26 MEM_BEGIN + 387 MEM_DATA (includes escaping) + 18 MEM_END |
| Host → application | 24 | 4 malformed + 4 split + 16 whole challenges |
| ROM → host | 36 | Three 12-byte replies |
| Application → host | 1,567 | 6 banner + 1,536 heartbeat + 25 PONG |

No linked C/assembly startup, application stack frame, static DRAM,
heap, ROM calls from the payload, RTOS, Wi-Fi or flash storage. This
doesn't count factory ROM or the separate backup stub. The host closed
the port with reset lines inactive and requested no reset. Power loss
or reset does not start this RAM experiment again.

## Device and backup controls

We selected one CH340 USB serial adapter by physical path. Chip ID,
ROM magic and 26 MHz crystal estimate matched across all three ROM
connections. The autobaud divider was 460, 460 and 456 respectively.
No chip ID, local port, backup or backup digest is published here.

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
- The stock esptool RAM stub, used only for backup reads, had 11,516
  bytes of text and 932 bytes of data. These aren't peak memory figures.
  It was not linked into M1. We returned to ROM before the application
  transfer. No flash erase, program or restore command was sent.

### The first preflight stopped

[The initial report](https://github.com/DonnieFi/esp-blood/blob/4ee331386bb75085bd7a684d4f0b2b57dec618ce/docs/esp8266/bench.md)
records a stop before sending any application bytes. At 74880 baud the
first and second reset logs differed only at byte 45 (zero-based):

```text
\r\n ets Jan  8 2013,rst cause:2, boot mode:(1,6)\r\n\r\n
\r\n ets Jan  8 2013,rst cause:2, boot mode:(1,7)\r\n\r\n
```

[Espressif's table](https://github.com/espressif/esptool/blob/9873d4ea12a887fdbe9e769b43c5a121401ba3c4/docs/en/advanced-topics/boot-mode-selection.rst#L200-L218)
defines cause 2 as external reset and `(1,x)` as UART download mode.
The initial host check incorrectly demanded identical ROM text. With
separate approval we allowed only the two exact 51-byte logs above,
kept the identity, backup, image and application checks, and made one
RAM attempt. The third log matched the second. We synchronized with
the ROM at 115200 baud without another reset and used esptool 5.7.0
`load_ram` without the stub.

## Check a capture without opening a port

The [summary](uart.json) contains counts, timings and SHA-256 digests.
The raw files and hardware controls stay off Git. A reproducer needs
the M1 file, the 74880-baud log and a duplex trace starting just before
MEM_BEGIN at 115200 baud and ending at heartbeat 512. Record each
nonempty chunk as a JSON line `[ns,"tx" or "rx","lowercasehex"]`,
where `ns` is elapsed monotonic nanoseconds at write start or read
completion, and directions are from the host's perspective. Follow
the probe schedule above. From the repository root:

```sh
set -eu
python3 tests/lx106/uart.py "$IMAGE" "$BOOT" "$TRACE" > .local/uart-report.json
python3 tests/lx106/uart_cases.py "$IMAGE" "$BOOT" "$TRACE"
# For the original capture only. A new run will have different timing.
cmp .local/uart-report.json docs/esp8266/uart.json
```

The verifier checks all three unescaped requests, including every
segment byte, ROM response status, application byte order, host probes,
timing and end of capture. [Mutation tests](../../tests/lx106/uart_cases.py)
replay one byte at a time and reject 19 changes including a watchdog
reset line, a bad entry point, wrong image, stuck pad, lost or extra
PONG, pauses, a second boot and truncation. These offline checks cannot
supply a visual witness.
