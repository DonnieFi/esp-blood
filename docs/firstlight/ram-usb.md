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

## ROM copy and call

The [transfer observer](../../tests/ram_copy.py) continues from the same
reset vector with all 902 host bytes, never preloading the application
or directing the PC. On two fills, two flags and two SLC profiles:

1. Require the full SYNC prefix, then the complete data request. Only
   the ROM may write the destination. Check **all 196 word stores**
   against their instruction addresses, order, destination and data.
   The ROM receives its command in a separate 808-byte workspace.
2. At the ROM's own indirect call require the 784 expected bytes,
   unchanged rest of the page, all 15 host-consumed replies, and the
   pinned register trace. The simulator then permits instruction fetch
   on the copied page. This guard is not a processor permission check.
3. Stop at the application entry, `0x40800000`. Verify the return
   address `0x40018b7a`, 16-byte-aligned stack, vector and interrupt
   state. The ROM removed the UART interrupt enable; it left **2** in
   both the CPU and controller masks on the SLC profile, or **0** in
   the zero-date contrast. The modeled RTC flashboot sample is unchanged.

All eight complete runs reached the entry. **52 incomplete runs**
cut the stream at 26 positions on each of two profile/fill pairs with flag 0,
including every interior 64-byte data-chunk boundary. Through 883
bytes there were no destination stores. At 884, 885 and 901 bytes the
entire payload was present but there was no call. This demonstrates
the difference between reception, copy and execution in those windows,
not an integrity or fault-tolerance guarantee.

```sh
python3 -B tests/ram_copy.py "$ROM_ELF" .local/supervised-beacon-peer1/supervised.elf
```

## Did the Blood app run? Did the peer receive anything?

**The documented SLC case runs the app but refuses output.** All four
flag/fill combinations stop at code 70. The [original program](../../firmware/supervised/probes/beacon.blood)
masks interrupts at CPU startup but does **not** clear the controller.
Its first peripheral read sees 2 at the enable register, not 0. It
never reads the reset flag, writes a byte or requests a flush. A host
seeing the download acknowledgements cannot infer application success.

The [single-core run](../../tests/ram_beacon.py) follows the ROM's own
call through Blood's stack setup and park. No CPU swap, jump by the
observer, descriptor reset, implanted reply or second boot stage.
It checks stack reads, USB operations, vector, interrupt state and
return code. Gates and additional idle status values are modeled;
no asynchronous interrupt delivery, independent DMA, countdown,
physical ownership, or clock progress is asserted.

In the **zero SLC date contrast only**:

- Four favorable runs write six bytes and request one flush. The
  marker is still absent at park. A separate host dequeue consumes
  `FL1:0\n` or `FL1:1\n` as appropriate.
- In four lost-flush runs the application still returns 74 or 75, but
  there is nothing to dequeue. Sixteen further runs with initial
  backpressure, final backpressure, stale cursor or no empty indication
  stop without a flush. A fragment may remain in the FIFO.

Separately, with the documented SLC sample, flag 0 and two RAM fills,
the observer withholds the host's final ROM dequeue. The ROM is about
to call the application, but **the observer** rejects the incomplete
exchange. These two stops are not firmware safeguards.

```sh
python3 -B tests/ram_beacon.py "$ROM_ELF" .local/supervised-beacon-peer1/supervised.elf
```

## CPU mask versus controller

The [instruction witness](../../tests/ram_witness.py) records the
ROM call, pre-instruction CPU snapshots, post-main ROM controller-enable
writes and the app's load and store operands. At all 11 startup boundaries the
documented SLC profile retains controller enable **2**, route **1**,
priority **1**. The contrast retains **0** with no modeled route or
priority entry (not an assumed read of zero). No pending interrupts
are injected. All sampled `mip` values are 0.

| Boundary (before instruction) | Documented SLC observation |
| --- | --- |
| Entry, +0 | `mstatus=8`, `mie=2`, ROM vector and stack |
| +4, after global mask | `mstatus=0`, `mie=2` |
| +8, before instruction fence | `mstatus=0`, `mie=0` |
| +0x1c, after vector readback | Both compare operands equal `0x40800300` |
| +0x24, before the app call | `sp=0x40810000` |
| First app load from `0x20001000` | **2** returned. Code 70, no app stores to peripherals. |

On both fills and both flags, the code hook observes 104,684 ROM and
51 application instruction boundaries on that path. The zero-date
contrast has 103,705 and 604 respectively, with 42 peripheral operations
including seven stores. These counts describe this exact emulator and
hook order. The existing park hook stops the core before the self-loop
executes. These are **not** cycles, wall time, energy or watchdog margin.
The witness rejects 856 changes to the eight captured records, including
each field of each startup sample. These are host checks, not guest
faults. Clearing CPU enables has not proved controller ownership, nor
would it resolve the unobserved interval before the first instruction.

```sh
python3 -B tests/ram_witness.py "$ROM_ELF" .local/supervised-beacon-peer1/supervised.elf
```

## Reproduce the complete experiment

Supply the [beacon toolchain](beacon.md#reproduce-the-full-experiment),
including esptool 5.7.0, the pinned Blood checkout, local [C6 rev0 ROM
ELF](rom.md), Unicorn 2.1.4, Node 24+ and @anomaly/tear 0.4.0. Use a
fresh lowercase alphanumeric tag.

```sh
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
bash tooling/check-ram-usb.sh ram1 "$BE" "$ROM_ELF"
```

The [offline replay](../../tooling/check-ram-usb.sh) rebuilds the
unchanged beacon twice, checks the pinned executable ledger and compares
eleven outputs including optimized IR, object, disassembly, map, ELF
and manifest. Then it runs the isolated RV32 beacon cases, the memory
peer, selection, transfer, app receipt and instruction checks above,
and the generated [beacon property](../../tests/beacon.tear.test.mjs).
That property exercises the app in isolation, not the ROM. No serial
or flash tool is invoked to contact a device.

The [cold relay experiment](beacon.md) and this experiment have
different entry histories. A scripted favorable cold console permits
a report; an ordinary SLC sample on this download route does not.
Neither demonstrates an electrically idle line, asynchronous safety,
or an operator-independent recovery path.
