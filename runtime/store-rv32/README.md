# A/B store on simulated RV32

For the separate 3,818-byte build with Blood startup, fault hooks and
bounded copy, see [the C6 source replay](../../docs/firstlight/c6-roots.md).
The commands and exhaustive cut results below refer to the original build.

From the repository root, use the [First Light tool versions and pinned
local blood-esp checkout](../../docs/firstlight/README.md#reproduce-it).
With Blood and LLVM on `PATH`, Unicorn and pyelftools on `PYTHONPATH`,
and `BE` set to that checkout:

```sh
/usr/bin/python3 -B tests/store_rv32.py "$BE"
```

The local package marker keeps this entry out of the parent clock build.
This is a staged fixture, not a separately buildable application.

The test stages the unchanged [store](../store/store.blood), its package,
the [host RAM NOR mock](../store/store_tests.blood) and this entry in a
fresh directory under `.local/`. The mock file is named `nor.blood` there
because release builds skip `*_tests.blood`. The host tests are not run.
The pinned lowerer checks the application's exact imports: a byte copy
bounded to 336 bytes and three non-returning Blood traps. The linker trace
must contain only `entry.o` and `app.o`, with no unresolved symbols.

Blood runs on RV32 in Unicorn with a 48 KiB stack including the 32 KiB
mock. It saves and loads 336 synthetic bytes, cuts a replacement one byte
short of its final magic (expecting -6), reloads the original into a fresh
buffer, then retries and loads the replacement. Python observes the entire
mock at each load and checks both slots, including headers, CRCs and the
torn magic. The hook assumes Blood 0.0.25's RV32 argument and struct layout.

Only executable code and the stack are mapped in that original test.
No peripherals, ROM, SDK,
C runtime, physical flash, real profile, boot or power-loss test is involved.

## Reproduce the prefix sweep

Use the same tools as above, plus Node.js 24+ and `@anomaly/tear` 0.4.0.
With Tear installed globally (or `TEAR_ROOT` set to its package directory):

```sh
bash tooling/check-store-cuts.sh ready "$BE"
```

For another run change `ready` to a fresh tag. The command refuses to reuse
either output directory. It builds the **unchanged probe** twice, compares
seven artifacts byte for byte and against the [recorded hashes](ledger.json),
reruns the original entry point, checks its calling convention and runs
160 boundary trials, a generated Tear property and the complete sweep.

### What counts as a commit?

Start with two valid, different records in 16 KiB slots. Replace the older
record. The test independently constructs the expected image with Python
little-endian packing and IEEE CRC-32. It checks **every store**, including
stores of unchanged bytes, and all 32 KiB of the resulting image. Non-erased
tails expose writes past the intended sector. The new record's CRC ends in
`ff`; an apparently complete CRC is not a commit.

| Completed byte stores | Last completed phase | Next load |
|---:|---|---|
| 0–4,095 | Erase incomplete | Previous record |
| 4,096–4,431 | Sector erased; payload incomplete | Previous record |
| 4,432–4,443 | 336-byte payload written; metadata incomplete | Previous record |
| 4,444–4,447 | Sequence, length and CRC written; magic incomplete | Previous record |
| 4,448 | Fourth magic byte written | Replacement |

For **each** target slot, the [runner](../../tests/store_cuts.py) tests all
4,449 prefixes in two ways:

- Limit the RAM NOR mock's byte budget. Require the actual Blood return
  code: `-4` for erase, `-5` for payload, `-6` for metadata or magic, or
  zero after completion. A uses sequence 23 → 24 and B uses
  `0xfffffffe` → 1.
- Give the mock its full budget and stop the CPU *before* the next erase
  or program byte store, or immediately after the last magic store before
  readback or return. Reverse the sequence cases: A wraps and B does not.

That is 8,898 budget trials and 8,898 direct CPU stops. Every recovery runs
the compiled `load` on a new CPU with a read-only device image. Only those
32 KiB carry over, not the old stack, registers or quota. The test observes
all 336 output writes, retries each incomplete replacement on another fresh
CPU and checks a final load. The boundary and generated tests overlap the
sweep; they are not additional distinct prefixes.

### Build and evidence limits

The [ledger checker](../../tests/store_ledger.py) replays LLVM linking,
optimization, code generation, assembly and final linking. It checks both
input objects, applies 24 relocations and accounts for all 3,944 executable
bytes: 3,346 Blood package bytes (including the test entry and mock), 526
Blood standard library, 22 generated glue and 50 assembly, including the
bounded copy helper. No linked C runtime, vendor archive or unattributed
bytes. Eight altered inputs must fail at specific checks. Independent REA
inspection of the pinned ELF matched its digest and little-endian RV32
identity; REA is not required by the replay.

The sweep uses the internal optimized calling convention of this exact ELF,
not a public ABI. Unlike the original entry test, it maps the simulated NOR
and buffers separately from the stack. The ELF reserves a 48 KiB stack in
a read-only, zero-file-size segment; the simulator supplies write permission.
This is **not** a deployable image. The model assumes stable reads and
ordered byte prefixes. It does not cover arbitrary erase patterns, physical
flash timing, a ROM backend, live pairing data or actual power loss.
