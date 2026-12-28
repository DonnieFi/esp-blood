# First Light · one-shot reset flag

**Simulation only.** The [passive probe](inherited.md) can distinguish
two inputs that give the same ROM banner, but reports only in a CPU
register. This separate [Blood program](../../firmware/supervised/probes/beacon.blood)
asks whether we could expose that difference in six bytes. It is not
the board-tested USB preflight and does not authorize an LED run.

## Application in isolation

Use the [pinned tools](README.md#reproduce-it) and a fresh tag:

```sh
python3 -B tooling/build_beacon.py obs1 --build "$BE" --check
python3 -B tests/beacon_rv32.py .local/supervised-beacon-obs1/supervised.elf
```

Two independent build directories matched at optimized IR, object,
link map, ELF, disassembly, manifest and [ledger](beacon.json). The
executable span is 782 bytes: 526 from Blood roots, 28 glue, 52
handwritten assembly and 176 alignment. No C runtime, vendor objects
or unattributed executable bytes in this image. REA independently
identified the same little-endian RV32 ELF and digest. None of this
counts the immutable ROM as our code.

The polling entry masks CPU interrupts and verifies its own trap vector
before using the stack. It refuses a pending or enabled interrupt
profile (70) or a reset cause other than 1 (71). This is an observation,
not a claim about the actual reset mechanism. Only the low six bits of
`LP_CLKRST_RESET_CAUSE` are used. Bit 5, `CORE0_RESET_FLAG`, chooses
`FL1:0` or `FL1:1`, followed by a single LF. The flag is not cleared.

* 72: output precondition failed before any byte. No TX writes.
* 73: stop after 1–6 bytes, without requesting a flush. The FIFO may
  contain a fragment; **no retry** or promise of automatic cleanup.
* 74 / 75: six byte writes, then a single `WR_DONE` request for flag
  0 / 1. This means **submitted**, not read by a host.

The [RV32 tests](../../tests/beacon_rv32.py) match every MMIO operation
and the stop code. Of 974 runs, 164 refused the CPU or interrupt
profile, 62 the reset cause, 108 the initial USB conditions and 636 a
later check. These include stale/advanced cursors: six writes with a
cursor of five do not trigger a flush. Four submitted the intended
record. The [Tear property](../../tests/beacon.tear.test.mjs) mixes
unrelated bits with faults at every prefix, including before flush.
With `TEAR_ROOT` set as in the [relay instructions](relay.md), run
`FIRSTLIGHT_BEACON_ELF=.local/supervised-beacon-obs1/supervised.elf node --test tests/beacon.tear.test.mjs`.
The longest observed
path hit 604 instruction hooks including the park boundary; observed
stack use reached 44 bytes. Neither is a silicon time bound.

## What the model must supply

The source uses the ESP-IDF v5.5.7 ESP32-C6 register definitions in
`soc/lp_clkrst_reg.h`, `soc/pcr_reg.h` and `soc/usb_serial_jtag_reg.h`.
Before each data write **and** the final flush request it requires the
modeled PCR USB device profile (low two bits 01), zero USB interrupt
enables, an exact low 16-bit CDC IN EP1 status and TX room. Initial
raw IN-empty must also be set. RX availability is ignored; the app
never reads RX data. It does not reconfigure the clock, acknowledge
interrupts, change pins or access the watchdog.

**Assumptions, not specifications:** the previous owner has finished,
the FIFO is drained, there is no other writer, and MMIO completes.
The profile assumes the CDC IN state stays 1, the read cursor is 0
and the write cursor advances visibly by one for each byte until
flush. The PCR reset field description is ambiguous; we test a bit
pattern, not a physical reset guarantee. Neither flag value certifies
that the passive probe would accept its other inputs. The register definitions alone do not establish this behavior.
A latched empty interrupt and `DATA_FREE` cannot prove ownership. A
change after a check can go undetected. A blocked load can still hang;
an inherited watchdog may still reset the chip.

[Physical decision: NO-GO](boot-review.md). No USB device, radio,
flash or live network is used here.
