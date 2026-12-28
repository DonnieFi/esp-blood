# First Light · a RAM-only diagnostic route

**Simulation only. Physical NO-GO.** This is a host-assisted experiment,
not autonomous boot or a procedure to try on a board. It uses neither a
serial port nor a flash target. The [recovery gate](boot-review.md)
remains in force. There are no changes to the installed bootloader,
watchdog configuration, security settings, app or credential storage.

## Fixed peer

The [memory-only peer](../../tests/ram_peer.py) accepts the exact
[one-shot beacon ELF](beacon.json). The single-segment image is
inspected in RAM. Only 782 executable bytes and two alignment bytes
belong to the transfer. No stack, ESP image header or digest is sent.

Using [the beacon prerequisites](beacon.md#reproduce-the-full-experiment)
and a fresh lowercase alphanumeric tag:

```sh
python3 -B tooling/build_beacon.py peer1 --build "$BE" --check
python3 -B tests/ram_peer.py .local/supervised-beacon-peer1/supervised.elf
```

Use esptool 5.7.0 **as a format library only**. Its command and SLIP
encoder write to a byte buffer. No loader is connected or initialized.
Independently check all four frames, the XOR checksum, pinned bytes and
lengths. The ordinary ROM request subset is SYNC, MEM_BEGIN, MEM_DATA
and MEM_END. Their 46, 26, 812 and 18 wire bytes occupy 16 modeled chunks
of at most 64 bytes each, not measured USB transactions. The peer
requires four banner packets, eight SYNC replies and three other
acknowledgements in order. None counts as a Blood report. Only a separate
consumed six-byte record for the expected reset flag is a receipt.
The record alone is not a freshness or authentication guarantee.

The host tests flip one bit at each of the 902 request positions, omit
frames, compare each drained request byte, alter queued data, reorder
distinct replies, truncate transfers and reject early, repeated,
wrong-flag and partial reports for both flags. This first test supplies
the expected replies itself: it tests host acceptance rules, **not**
application execution, ROM rejection or actual receipt by a device.

### Important transport distinction

This is not a whole esptool connection. In the pinned version the C6
post-connect path can issue watchdog-changing operations on USB Serial/JTAG.
The normal RAM-end helper can also tolerate a missing response from a ROM
target. Neither behavior is used to infer a successful handoff here. No
connection, reset, watchdog change, register command, stub or flash
command is part of the host transcript.

## Original ROM to download wait

The [selection test](../../tests/ram_select.py) begins at the reset
vector of the pinned [C6 rev0 ROM](rom.md), not at a download function.
It reuses the full reset, ROM instruction and initialization checks.
The synthetic boot input selects the ROM's normal download path. This
model assumes the stock, unprovisioned read profile, not the identity,
security state, strap, permissions or recovery path of a real chip.
The ROM's own setup requests are recorded; permission effects and
asynchronous peripheral activity are not simulated. No external
interrupt is delivered. No flash data is mapped. The virtual USB port
models a single writer with room for the next byte and immediate host
consumption after each ROM flush. This does not model enumeration,
real transfer speed, SDIO DMA, or USB backpressure.

The additional UART, HINF, SLC and HOST reset samples follow the
[C6 v5.4.2 register headers](https://github.com/espressif/esp-idf/tree/v5.4.2/components/soc/esp32c6/register/soc).
Pin samples are synthetic. The SLC date register is modeled both at
its documented default (554182400) and, **only as a contrast**, zero.
The latter skips SLC setup here. Neither represents a measurement on
the board or a request to change the register.

- The ROM reads the retained first word of its SDIO descriptor at
  `0x4087f458`. The first read is constrained by PC, size and initial
  fill. After setup, both `0x8043010c` and `0x9043010c` occur: bit 28
  varies with that prior byte. Six fill patterns test this dependence.
  No inference about DMA or external pin behavior.
- With the documented SLC sample, the ROM routes SLC0 to interrupt
  line 1. At SYNC wait both the CPU and controller enable masks are
  `0x22`; with the zero-date contrast they are `0x20`. The two reset
  flags give the same banner despite distinct register read traces.
- Twelve runs check the exact prefix through the eighth SYNC response.
  The peer consumes four banner packets and eight responses. The initial
  46 request bytes are delivered from the virtual host. Only a separate
  four-byte shared slot and the 44-byte decoded request buffer were
  written in the low ROM workspace. These ranges have initialized-read
  guards; the decoded request must match the sent bytes. Two no-host runs
  print the banner but receive nothing. In two further runs the SLC
  STOP request never sees PARK: the ROM keeps polling before printing
  the final wait line. These are finite instruction windows, not timeouts
  enforced by firmware.

```sh
python3 -B tests/ram_select.py "$ROM_ELF" .local/supervised-beacon-peer1/supervised.elf
```
