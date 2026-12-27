# First Light · startup experiment (offline only)

This separate SRAM ELF is **not** an ESP image or boot approval. It does
not change [the timed build](../../docs/firstlight/README.md) or resolve
the [boot review](../../docs/firstlight/boot-review.md).

Use that build's LLVM 19 tools (including `llvm-objcopy`), Unicorn and
pyelftools. From the repository root, point at an existing timed build:

```sh
python3 -B tests/startup/verify.py .local/firstlight
```

The test checks `app.o` and `entry.o` against the checked-in timed hashes.
In temporary storage under `.local/` it renames the original entry symbol
to `abi_entry` and links [a prefix and trap](entry.s) with those objects
and the original RAM script. The stack setup, app, peripheral primitives
and ordinary return park are unchanged. The existing timed receiver runs
all nine scenarios on the new ELF.

## What the fault tests show

- Start with machine interrupts enabled but none pending, a stale vector
  and an invalid SP. The first instruction clears `mstatus.MIE`. Require
  `mie=0` and a 256-byte-aligned direct `mtvec` before handing off, with
  neither stack nor MMIO mapped during this prefix.
- Model an illegal instruction before stack setup, then in a separate run
  a load access fault at the first RMT status load after a decoded colour
  start. Unicorn does **not** model C6 trap delivery here: the fixture
  supplies `mcause/mepc/mtval`, poisons SP and resumes at the observed
  `mtvec`. The handler itself executes in Unicorn.
- Three CSR reads retain the record in `t0/t1/t2`; the next 29 observed
  instructions must stay at the fault self-loop, with no data access
  anywhere in the handler. No retry, stop or clear is issued. Output is
  unknown; a transfer may continue. This is an instruction bound to park,
  not a time bound, a durable record across reset or a recovery mechanism.

## Stop conditions beyond simulation

- No evidence yet of live handoff privilege, SRAM permissions, instruction
  synchronization, C6 CSR/vector behavior or interrupt source quiescence.
  Masking does not clear pending sources, cover the handoff gap before the
  vector is installed, or establish NMI or nested-fault handling.
- Stop if inherited RTC/LP, super or timer-group 0/1 watchdog states,
  actions or deadlines are unknown. Live evidence of those states and
  bounds for startup, progress and fault handling are missing. This proof
  neither configures nor feeds watchdogs; park could end in a reset loop.
- Stop without evidence of clock selection, enable, reset release and
  actual rates: SYSTIMER unit 0 at 16 MHz (40 MHz XTAL / 2.5) and RMT
  PLL_F80M at 80 MHz with TX0 / 8. VALID and TX status do not establish
  frequency, PLL readiness or pin waveforms. Only the scripted clocks
  and responses are exercised here.
