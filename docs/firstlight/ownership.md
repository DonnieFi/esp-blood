# First Light · both pins, one RMT group

The [original experiment](takeover.md) qualified GPIO9, then entered the
old driver. This [standalone Blood probe](../../firmware/supervised/pins.blood)
stops **before** configuring an output or starting any transfer. It
assumes safe, exclusive access with bounded reads and writes. No board,
GPIO, radio or physical button is used.

## Contract

- Require quiet CPU/controller state, APB and function clocks, IOMUX
  clocks, GPIO gating, both pad holds clear, no HP pad isolation request
  or pad hold/sleep policy in active, modem or sleep mode. Refuse pin
  interrupts, wake, pending status, open drain, input sync override,
  sleep selection, filtering and conflicting pulls. Both output enables
  must be zero; GPIO8's software latch must already be low.
- Check PCR **before** RMT access. Require a reset-like source, memory
  controls, limits and configuration, no RX or TX activity, RAM error,
  synchronised start, enabled or raw RMT interrupt. TX0 will need two
  blocks, so TX1 is not an independent resource. Read triggers are not
  replayed. TX_STOP and RX memory ownership are checked.
- Check the other 29 of the C6's 31 valid outputs for either RMT route.
  Check all 94 declared input selectors for either pad and refuse matrix
  assignments to either RMT RX input. Skip holes in the register map.
  Inversion does not hide a route. The default data path (selector
  `0x80`) and disabled software path (`0x280`) are the only two
  permissible entries on either target.
- Perform two complete checks, including unchanged target routes.
  Immediately recheck both enables and each target before changing
  only its OE source from `0x80` to `0x280`. Read back each write.
  Recheck the whole contract, even on the no-write path. Park with
  3 on first refusal, 4 on later failure, 0 on acceptance. A later
  failure may leave a pin disconnected. No rollback or second attempt.

The [SDK](https://github.com/espressif/esp-idf/tree/v5.5.7/components/soc/esp32c6)
defines register fields, not the state handed over by a loader. Its
immediate force-hold commands are write triggers. We cannot observe their
history. The checks do not guarantee atomic snapshots, exclusive access,
no outstanding peripheral work, physical levels or safe strap sampling.
An unrecognized warm profile is **not** repaired by resetting the group.

## Repeat offline

Use [the same toolchain](supervised.md#build-and-replay). For the
[header comparison](../../tests/pin_registers.py) point `IDF_PATH` to
an unmodified ESP-IDF v5.5.7 checkout.

```sh
python3 tests/pin_registers.py "$IDF_PATH/components"
python3 tooling/build-supervised.py "$BE" --probe pins --name supervised-pins
python3 tests/supervised_pins.py .local/supervised-pins/supervised.elf
```

The header check pins ten files by aggregate hash. It compares the
fixture's pad and gate addresses, sparse input slots, output routes, PMU
bits, and 20 RMT/PCR addresses, masks and reset values with declarations.
[RV32 bus transcripts](../../tests/supervised_pins.py) then check
all four eligible route pairs, benign strobes and an unrelated input,
690 initial refusals and 182 later refusals, including alias drift and
lost writes. Every case checks the exact accesses up to park.

Two clean builds matched. REA identified RV32 little-endian. ELF SHA-256:
`a6e06f057fabc3297341eedcc2d0e8f9386c82afd5b546ff3324473efd08ac21`.
This is [not a physical trial](boot-review.md).
