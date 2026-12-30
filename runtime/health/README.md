# Progress supervisor · offline only

The [Blood-source service replay](../service-rv32/README.md) replaces
the assembly entry and exchange. The original control follows.

Put [Blood 0.0.25](https://github.com/anomalyco/blood/releases/tag/v0.0.25)
first on `PATH` for both setup and testing. The test-only dependency
`pkg/verify` is locked to that release. From the repository root, populate
the cache once while online before running offline.

```sh
blood --version
(cd runtime/health && blood pkg fetch)
```

From the repository root with the [First Light toolchain and local
blood-esp checkout](../../docs/firstlight/README.md#reproduce-it):

```sh
(cd runtime/health && blood check && BLOOD_NO_VERDICT_CACHE=1 blood test --engine native && blood lint)
python3 -B tests/health_rv32.py "$BE"
python3 -B tests/runtime_rv32.py "$BE"  # separate parent clock probe
```

The host suite compares the supervisor with an independent model across
1,000 seeded traces of 24 steps each. A second property checks seven invalid
handoffs. A negative control widens the deadline and checks that the same
model detects a service decision at the exclusive limit. This samples the
host policy without running a verifier on the board.

The host tests call [the Blood policy](supervisor.blood) directly. The RV32
test lowers the same package with the pinned retargeter and links only the
application and an entry/exchange stub into a temporary SRAM ELF. Unicorn
injects scripted words and checks every reply. The protocol allows up to
31 commands plus stop. Each trial is limited to 20,000 instructions and
one second.

- Only explicit reinitialization can arm the supervisor. Require exactly
  status bits 1 (watchdog active), 2 (clock known), 4 (all budgets accounted
  for), a fault-free baseline and synthetic ticks satisfying
  `0 < period < deadline < remaining <= 0x7fffffff`. The conservative
  remaining budget starts at that baseline and must fit before u32 rollover.
- An epoch begins at reinit or the previous SERVICE. Both scheduler and
  worker completion counters must advance in it. SERVICE (1) requires a
  changed snapshot at age `[period, deadline)` and consumes both credits.
  WAIT (0) never moves either expiry. No decision renews the original budget.
- Any fault, invalid handoff, clock stall/backstep, counter regression or
  reaching either exclusive expiry latches DENY (2). Assume a single owner,
  coherent truthful snapshots and no hidden counter wraps between calls.

These are decision tests, not a watchdog model. No register access, feed,
physical timing, startup or recovery is demonstrated. The probe cannot
detect fabricated progress or report expiry while nobody calls it.
