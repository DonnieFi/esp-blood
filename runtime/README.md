# RV32 clock and trap probe — offline only

The [Blood-source version](clock-rv32/README.md) replaces the assembly
entry, counter reads and trap handler, including machine interrupt return.
It replays the tests below against the reference and two independent builds.

## Original control

From the repository root, use the [First Light tool versions and local
blood-esp checkout](../docs/firstlight/README.md#reproduce-it):

```sh
python3 -B tests/runtime_rv32.py "$BE"
```

The test reuses the pinned shard lowerer and SRAM linker script, **not**
the First Light application or its evidence. It links only the generated
Blood application object (including its entry wrapper) and this directory's
`entry.s`. The temporary ELF under `.local/` has no linked C runtime.
It is not an ESP boot or flash image.

- Blood waits for eight cycles using high/low/high samples and wrapping
  64-bit subtraction. All attempts, even torn reads, count toward a limit
  of 16. Return 0 means elapsed; 1 means exhausted. This bounds polling,
  not wall time. Assume less than one full 64-bit period between samples
  and a monotonic counter modulo that period.
- Unicorn executes the CSR reads; the test substitutes deterministic values
  before each return. Cases cover normal and last-attempt completion, stuck
  and torn counters, 32-bit rollover, 64-bit wrap and a preemption spanning
  an entire low-word period.
- The test supplies trap-entry state and jumps through the installed direct
  vector. RV32 code handles a one-shot machine timer interrupt, masking only
  MTIE and returning via `mret`. Other causes park with `mcause` in t0 and
  `mepc` in t1. The test checks restored registers, PC and interrupt enables.

No peripherals are mapped. The probe neither disables nor feeds a watchdog.
It does not test physical clocks, watchdog expiry, interrupt routing, timer
acknowledgement or boot. The simulator stops at the terminal park labels.
