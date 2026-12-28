# First Light · waiting for END

The [strict control](transmitter.md) sampled END during the
interval that contained the nominal completion time. It was correct to
refuse an ambiguous observation but unnecessarily hard to satisfy.
The [paced path](../../firmware/supervised/driver.blood) changes **when**
it looks. It does not lower the minimum time or accept END without
observing activity.

| RV32 profile | Same 40 scheduled first frames | More evidence |
|---|---:|---|
| Strict | 15 accepted, 25 refused | Unchanged 233 scripted outcomes |
| Paced | 40 accepted, 0 refused | All three frames decoded on each run; 12 boundary runs and 31 fault refusals |

These are simulated schedules, not independent measurements of real
latency, colours or reliability.

## Contract in 16 MHz ticks

1. Bracket START within 128 ticks. Require at most 512 ticks per
   polling interval. Fail on an error, lost time or 512 expired polling
   iterations. Do not advance on elapsed time alone.
2. Require an observed busy state in a poll whose **start** is at least
   4,096 ticks after the post-launch snapshot and before the nominal
   minimum D (5,402 dark; 5,415 lit). Then read only the clock until
   that minimum is reached. We rely on latched flags.
3. Require clean idle END at or after the minimum, observed by D+1,280
   ticks from the *pre*-launch snapshot. Acknowledge just END and
   recheck the pins, group and cleared flags.

For the modeled schedules with periods of 16–512 ticks, the first
eligible busy sample is no later than 128 + 4,096 + 2 × 512 = 5,248
ticks after the pre-launch snapshot. It precedes either nominal finish.
The terminal read and following timestamp take at most D + 128 + 2 × 512
ticks. A modeled /3 transfer ends before 4,096 ticks and cannot supply the
late witness; /5 finishes too late. This does not exclude a smaller rate
error, an early END latched during the final wait, lost flags or changes
between asynchronous reads. It cannot certify an optical waveform.

The [responsive fixture](../../tests/supervised_pace.py) derives time to
completion from the **decoded RV32 writes**. It supplies status when
queried, not a list of scheduled END replies. It models co-sampled
flags and FSM, not core cycle costs. Tests inject faults into each frame,
including stale END, missing activity, a latched error, a stuck FSM and
both wrong dividers. The [Tear property](../../tests/pace.tear.test.mjs)
also changes sampling phase, launch location and counter wrap, comparing
a valid run to a wrong divider at the same settings.

## Reproduce

Use the [supervised tools](supervised.md#build-and-replay), Node.js 24+
and globally installed `@anomaly/tear` 0.4.0. Use fresh directories.

```sh
python3 tooling/build-supervised.py "$BE" --probe tx --name supervised-tx
python3 tests/supervised_tx.py .local/supervised-tx/supervised.elf
python3 tests/tx_strict.py .local/supervised-tx/supervised.elf
python3 tooling/build-supervised.py "$BE" --probe pace --name supervised-pace
python3 tests/supervised_pace.py .local/supervised-pace/supervised.elf
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
PBT_SEED=5415 node --test tests/pace.tear.test.mjs
```

The shared implementation at `85e268b` changed strict code layout, not its measured
outcomes. Compare ELF SHA-256, **not** repository language statistics:

- Strict at that commit: `750d7f5c0dfec1f798bc640623305483de77cc4a2e56056204534891506cea18`.
- Paced at that commit, matched on a clean rebuild, REA RV32 little-endian:
  `f4ae55b8fcea95d550007ac45bcae31c1f15a03ad3768600bc2963c0761ad78d`.

The later [session](session.md) adds a supervised pre-START recheck.
This changes code layout again. Both controls rebuilt twice and repeated
the same results. Current strict and paced ELF SHA-256, respectively:

- `fb650bc9f3b87870eb48c3c14f967aafc4ffea4ff7afd17751b7a393c5013f17`
- `b226d85b0647818d7640234b25b81d6ed3531b67dc3ab2bcdff45387fa788f5b`

The [physical gate](boot-review.md) remains closed.
