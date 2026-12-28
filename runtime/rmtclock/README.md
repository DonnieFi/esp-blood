# RMT clock settings · ESP32-C6

**The pinned First Light application matches Espressif’s legacy driver
encoding.** The modern driver sets one additional bit. Treat both as
register settings, not a measurement of the LED waveform.

## Two encodings, one intended rate

With PLL_F80M selected and enabled, group /1 and TX0 /8, the intended
rate is 10 MHz (100 ns per tick). ESP-IDF v5.4.2 uses these arguments for
the integral, denominator and numerator parameters:

| Driver | Group arguments | PCR at +0x30, bits 22:0 | CH0 divider, bits 15:8 |
|---|---|---|---|
| [Legacy](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/driver/deprecated/rmt_legacy.c#L611) | 1, 0, 0 | `0x00500000` | 8 |
| [Modern](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/esp_driver_rmt/src/rmt_common.c#L200) | 1, 1, 0 | `0x00500040` | 8 |

The C6 [HAL](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/hal/esp32c6/include/hal/rmt_ll.h#L141-L175)
writes the denominator argument to B, starting at bit 6. The generated
[register comments](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/soc/esp32c6/register/soc/pcr_struct.h#L284-L295)
label A and B the opposite way. Do not infer how the chip handles zero
fractional fields from these names.

To check the reference, we ran the unmodified HAL setters on RAM-backed
PCR and RMT structures on the host, not in First Light. For each row,
call `rmt_ll_set_group_clock_src` with TX0, PLL_F80M and the listed
arguments, enable the group via `rmt_ll_enable_group_clock`, then call
`rmt_ll_tx_set_channel_clock_div` with TX0 and 8. GCC and Clang agreed
on all eight combinations with input register words 0, `0x00501000`,
`0xffffffff` and `0x5a5a5a5a`. No vendor object enters the probe.

## What the Blood probe does

[The separate diagnostic](main.blood) reads the PCR bus gate and reset,
then the group clock, then the TX0 divider. It stops on a bad field.
Two consecutive observations must agree: 1 identifies legacy, 2 modern,
0 unknown or changing. **None authorizes transmission.** A stable owner
and safe MMIO access are prerequisites: two samples cannot exclude a
transient change, including bus gating between the PCR and RMT reads.
This is not a test of PLL lock, divider activation, duty cycle or frequency.

The [test](../../tests/rmt_clock_rv32.py) captures the configured
values at clear, press and release from the pinned [takeover
application](../../docs/firstlight/takeover.md) in simulation. Each
snapshot is replayed twice into the separate probe, not sampled twice
on the board. All three identify legacy. The original application and
its strict receiver are unchanged. A second set of tests flips each of
32 bits at each of six reads for both driver settings. The probe reports
unknown in 132 cases and ignores all 252 changes outside the clock masks.

## Reproduce

Use [the standalone prerequisites](../../docs/firstlight/standalone.md#reproduce)
and a fresh output name:

```sh
python3 tooling/build-standalone.py "$BE" --claim-boot --name standalone-clock-input
python3 tests/rmt_clock_rv32.py "$BE" .local/standalone-clock-input/standalone.elf
```

The probe links 184 bytes compiled from Blood and a 4-byte LLVM volatile
read helper. Two builds produced the same executable text (SHA-256
`92203ba6a3a6db6828a3bef36c3b55e6b1217e4790be3193f8a652d328ef92e2`).
No flash image or device interaction is involved.
