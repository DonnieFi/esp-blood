# Two baselines, not one firmware percentage

The [First Light app ledger](elf-ledger.md) covers neither the older USB
preflight nor the original second stage. Here is the separate accounting
for those **two different ELFs**. They do not run side by side with the
supervised application as one executable.

| File-backed executable bytes | USB preflight | IDF v5.5.7 second stage |
|---|---:|---:|
| Blood-root output | 274 | 0 |
| Generated wrapper / glue | 14 | 0 |
| Explicit assembly | 260 | 240 |
| C runtime or SDK C-origin | 944 | 15,870 |
| Opaque vendor archives | 0 | 0 |
| Mixed / unknown | 8 | 0 |
| Linker fill | 4 | 16 |
| ELF-only prefix | 0 | 2,320 |
| **Total executable PT_LOAD** | **1,504** | **18,446** |
| **Executable sections only** | **1,504** | **16,126** |
| Packed file, **not** the code denominator | 65,936 | 22,064 |

The [JSON ranges](baseline-ledger.json) use absolute virtual addresses
and byte lengths. The SDK is Espressif code. Its identifiable C source
archive members are counted by source, **not** as closed radio blobs.
ROM routines called at fixed addresses are not part of either ELF.

## USB preflight

The original [board check](../../firmware/preflight/main.blood) contains
only Blood application source, but the upstream build uses a C runtime.
Rebuild using the [preflight instructions](../../README.md#build-without-flashing).
Then run:

```sh
python3 tooling/baseline_ledger.py --upstream "$BE" --check
python3 tests/baseline_ledger_check.py
```

[The checker](../../tooling/baseline_ledger.py) pins the assembly, C and
linker-script inputs from [blood-esp](https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/compiler/rt),
plus the optimized IR (excluding its directory-specific first-line
ModuleID comment). It regenerates both objects and requires a byte-identical
link from exactly those two inputs.

- The vector table, entry and trap handler consume 248 assembly bytes.
  Three inlined CSR writes account for another 12.
- Three C volatile operations survive inside the Blood report routine.
  Their 12 bytes count as C, not Blood. Two address loads (8 bytes)
  combine a Blood argument with inlined C and are deliberately left
  unattributed. The remaining C-origin routines include startup, delays,
  clock reporting, UART flush and trap diagnostics.
- Link-time optimization means these are reviewed origin assignments
  for this exact build, not source-language tags on every instruction.

## Original second stage

The separate [saved SDK artifacts](loader-reference.md), including the
exact GNU link map, are required for the following additional check.
They are not redistributed. This is a replay of pinned evidence, **not**
an independent SDK rebuild.

```sh
python3 tooling/baseline_ledger.py --sdk "$IDF_BUILD" --check
python3 tests/baseline_ledger_check.py --sdk "$IDF_BUILD"
```

Every non-fill executable byte must agree between SDK archive membership
and a C99 DWARF line interval. This is not attribution by file extension.
Of those 16,110 bytes, separate 52 CSR instructions, one compressed
[breakpoint](https://github.com/espressif/esp-idf/blob/v5.5.7/components/riscv/include/riscv/rv_utils.h#L442)
and fifteen compressed [fault-assertion words](https://github.com/espressif/esp-idf/blob/v5.5.7/components/esp_common/include/esp_fault_internal.h#L67)
as explicit assembly. The zero assertion words are not dead space.
The GNU map separately identifies 16 bytes of tail fill.

The first ELF segment includes the file header and alignment before
`0x4086b910`. Those 2,320 bytes are not packed into flash. Both executable
sections match the packed bytes, with two additional word-packing bytes
on the loader section. Data and image framing are not executable code.
A [raw program-header walk](../../tests/baseline_ledger_check.py) checks
both ledgers and rejects two deliberately inconsistent map copies.
Independent REA inspection confirmed both ELF hashes, RV32 and little
endian. None of these checks boots or modifies a board.
