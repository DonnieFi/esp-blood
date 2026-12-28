# C6 USB Serial/JTAG diagnostic — offline only

Use the [First Light tool versions and pinned blood-esp source](../../docs/firstlight/README.md#reproduce-it).
From the repository root:

```sh
python3 -B tests/usb_rv32.py "$BE"
python3 -B tests/runtime_rv32.py "$BE"
```

The separate Blood package emits only `ALIVE\n` (hex `41 4c 49 56 45 0a`).
One owner retains a cursor across calls. Each call reads EP1_CONF at most
six times, once per prospective byte. A clear DATA_FREE stops immediately;
it does not distinguish a full FIFO from an absent host. The return codes
are:

- **0**: all six bytes written and WR_DONE requested, **not** delivery.
- **1**: busy before starting. No byte or flush written.
- **2**: unfinished prefix. No flush; the next call continues at the first
  unwritten byte, never appending a fresh line to the fragment.

The probe calls twice and returns the two codes in the high and low nibbles.
It assumes an initially empty, configured FIFO with no competing writers,
reset or loss of queued bytes. A stalled prefix can remain indefinitely;
the call does not wait for recovery. This is not atomic delivery.

Register source: ESP-IDF v5.4.2 C6
[base](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/soc/esp32c6/register/soc/reg_base.h#L27)
and [EP1 definitions](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/soc/esp32c6/register/soc/usb_serial_jtag_reg.h#L14-L50).
Only 32-bit accesses: write one byte to 0x6000F000; read bit 1 or write
only bit 0 at 0x6000F004. No RX reads, commands or initialization.

The temporary SRAM ELF links only Blood and the existing assembly entry/MMIO
helpers, without C runtime, ROM or SDK. Unicorn scripts status, checks exact
bytes and flush boundaries, and tests every mid-line recovery point plus
corrupted traces. Each run must reach `park` within 2,000 instructions and
a one-second simulator timeout. No real USB, boot or timing is tested.
