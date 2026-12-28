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
