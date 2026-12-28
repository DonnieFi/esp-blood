# GPIO9 takeover · conditional simulator proof

**Not a boot image.** This variant investigates one reason [the strict
guard](standalone.md#guarded-boot-variant) would refuse a boot: the C6
GPIO9 output selector defaults to `0x80`, not `0x280`. The data source
is GPIO_OUT, but the enable source is not yet software. The value on a
real board after its loader runs is unknown.

## What changes

[Blood source](../../firmware/firstlight-machine/claim.blood) runs before
the original LED program. Assume an exclusive, stable handoff, no global
forced hold and no external contention. Check GPIO8/9 individual holds, HP
pad isolation, HP hold/sleep policy in active, modem and sleep modes, GPIO9
mux and sleep override, and a cleared GPIO9 output-enable latch.

- Only `0x80` may be changed. Set bit 9 once to select the already disabled
  software enable and check the full route immediately. Never force release
  of a hold, toggle the output latch or try alternative routes.
- An exact `0x280` needs no write. Refuse all other words. Recheck every
  prerequisite and the final route before the first application write.
- Park with 3 on precondition failure, 4 on revalidation failure (including
  when no write was needed). The original application retains statuses 1/2.

The PMU's immediate force-hold controls are self-clearing commands, **not
readable status**. Reads are not atomic. The program cannot prove an
initially undriven pad, glitch-free switching, or a stable physical level.
This simulation does not establish clocks, watchdog service or a complete
GPIO8 handoff. See the [boot review](boot-review.md).

## Reproduce offline

Use the [standalone dependencies](standalone.md#reproduce) with fresh names:

```sh
python3 tooling/build-standalone.py "$BE" --guard-boot --name standalone-guard
python3 tooling/build-standalone.py "$BE" --claim-boot --name standalone-claim
python3 tests/claim_boot.py .local/standalone-claim/standalone.elf .local/standalone-guard/standalone.elf
```

[The receiver](../../tests/claim_boot.py) ran the two eligible routes,
including a button cycle, a TX recovery and a stalled timer on each.
46 one-bit hazards were refused before any write. 94 revalidation cases
stopped before application writes: 46 changes on each route plus a dropped
write and a reverted selector. The unmodified strict guard refuses the
reset-route fixture. Tear's existing BOOT property exercises that strict
control, not the new takeover mode.

| SRAM ELF | Function bytes | Alignment | Total RX |
|---|---:|---:|---:|
| Strict guard | 1,898 | 164 | 2,062 |
| Conditional takeover | 2,082 | 236 | 2,318 |

The 2,082 bytes include 2,030 application bytes and 52 startup, trap and
I/O bytes. The latter include seven explicit RV32 instructions. No C object
is linked. This is not the whole device firmware. The strict and default
ELFs remain byte-identical to their previous builds.

Takeover ELF SHA-256: `317fd0e6b4506b97d6d31c2ac80cefaa24b593dfbefedfe9d49233a853e6cab6`.

Register definitions (ESP-IDF v5.4.2, not a claim about the installed loader):
[route](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/soc/esp32c6/register/soc/gpio_reg.h#L5313-L5347),
[individual hold](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/soc/esp32c6/register/soc/lp_aon_reg.h#L146-L157),
[power policy](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/soc/esp32c6/register/soc/pmu_reg.h),
[force-hold commands](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/hal/esp32c6/include/hal/gpio_ll.h#L573-L590).
