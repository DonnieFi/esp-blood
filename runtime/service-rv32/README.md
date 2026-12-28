# Blood entry and exchange for two runtime services

The [cooperative queue](../queue/README.md) and [progress supervisor](../health/README.md)
have separate RV32 programs. The new build removes the assembly entry, assembly
callback and generated executable entry wrapper from both. The original
controls remain runnable.

From the repository root with the [pinned First Light tools](../../docs/firstlight/README.md#reproduce-it),
Unicorn and pyelftools, choose a new lowercase alphanumeric tag:

```sh
python3 -B tests/service_sources.py "$BE" services1
```

The [replay](../../tests/service_sources.py) builds both old controls and two
fresh copies of each new program. It checks the control hashes, 29 recorded
artifacts and both independent builds. It exercises the same two queue
sequences (order, exhaustion, ownership and reuse) and the original supervisor
suite (handoff, progress, deadlines, rollover, faults and reinitialization).

| RV32 executable bytes | Old span | Blood reset | Blood policy | Blood callback | New span |
| --- | ---: | ---: | ---: | ---: | ---: |
| Queue | 336 | 10 | 370 | 2 | 382 |
| Supervisor | 526 | 10 | 510 | 2 | 522 |

These are independent programs. Both use the same [reset](reset/main.blood)
and [exchange](exchange/main.blood). The [build](../../tooling/service_roots.py)
keeps the exchange in a separate object so LLVM cannot remove the call. It
checks each object's imports, reconstructs relocated instructions and accounts
for every executable byte in the [ledger](ledger.json). Each ELF contains
only the reset, policy and exchange objects. Neither includes a C runtime,
handwritten assembly, linker padding or an unresolved import. REA
independently checked both ELF identities and RV32 little-endian format.

**The exchange is an identity function, not a driver.** With the simulator
hook absent, it returns its input unchanged, including all 32 bits set.
During the scripted tests, Unicorn reads the previous reply and supplies
the next command through register `a0` at that boundary. The queue uses
a fixed pool, not a general-purpose allocator or preemptive scheduler. The
supervisor decides whether service is justified; it never feeds a physical
watchdog. There is no radio, flash access, device or node connection.
