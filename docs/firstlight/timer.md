# Before BOOT · qualify inherited SYSTIMER activity

**Offline RV32 experiment, not an ESP image.** The [Blood prelude](../../firmware/firstlight-machine/timer.blood)
runs after the [standalone entry](standalone.md) sets up the trap vector
and stack, before the [GPIO9 claim](takeover.md) or any LED write. It does
not start a disabled clock, change the mux, disable a watchdog or replace
the application's post-init low interval.

| Return | Required observations |
|---|---|
| 5 on mismatch | PMU bus/function clocks for SYSTIMER, IOMUX and RMT; PCR bus on and reset released; XTAL selected and enabled; LP bus indicator, two matching 40 MHz software records; register clock and unit 0 on, no stall, unit 1, alarm, interrupt or ETM conflict. |
| 6 on mismatch | Clear VALID and observe it low. Request a capture. Allow 64 polls, read low/high twice, reject reserved high bits or changed values and confirm VALID. |
| 7 on mismatch | Each of two forward intervals between three 52-bit captures must be 1–16,000 ticks inclusive. Check the expected high word even across low-word rollover. |

Recheck the full profile before each capture and once after the last.
Clear VALID before passing control. The only prelude writes are to
UNIT0_OP. The inherited clock and latch semantics are explicit **model
assumptions**. The reset bit follows the [HAL's 1 then 0 reset pulse](https://github.com/espressif/esp-idf/blob/v5.5.7/components/hal/esp32c6/include/hal/systimer_ll.h#L59-L63),
not the contradictory register comment. See the [PMU mapping](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/include/soc/pmu_icg_mapping.h),
[PCR](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/pcr_reg.h#L516-L552),
[SYSTIMER](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/systimer_reg.h)
and [XTAL encoding](https://github.com/espressif/esp-idf/blob/v5.5.7/components/hal/esp32c6/include/hal/clk_tree_ll.h).
A stored value is not a frequency measurement. A 16,000-tick cap is a
policy, not an independently measured millisecond.

## Reproduce

Use the [standalone toolchain](standalone.md#reproduce) and a fresh name.
For Tear, use Node 24+ and @anomaly/tear 0.4.0 as in the
[guard instructions](standalone.md#tear-property-test).

```sh
python3 tooling/build-standalone.py "$BE" --timer-boot --name standalone-timer
python3 tests/timer_boot.py .local/standalone-timer/standalone.elf
node --test tests/timer.tear.test.mjs
```

[The receiver](../../tests/timer_boot.py) checks 236 gate faults, including
matching but wrong crystal records, 19 snapshot faults and 14 interval
errors. Each stops before the first GPIO or LED access. Both eligible
routes retain the original button, TX recovery and clock-fault tests.
[The Tear property](../../tests/timer.tear.test.mjs) runs the compiled
ELF on two sequences with identical low words but different high-word
progress. Use `FIRSTLIGHT_TIMER_ELF` for another fresh timer build.

Two builds matched (ELF SHA-256
`b1ba5c8a6cf5ef519cfb245da2e703905dc27990f8d54344565aa662e6d34026`).
REA identified the same RV32 little-endian artifact. The 2,830 RX bytes
include 2,566 application and guard function bytes, 52 reset, trap and
I/O bytes and 212 bytes of alignment. The standalone machine boundary
remains. No C object is linked. Default, strict and claim ELFs still
match their reference builds.

## What remains open

This is a preflight, not sustained monitoring. The original application
resumes its low-word-only timer protocol. An exclusive owner, accessible
registers, bounded MMIO, a stable source, physical clock rates, watchdog
budget and electrical safety are not established. [Do not flash](boot-review.md).
