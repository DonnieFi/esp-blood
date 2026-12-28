# First Light · linked executable bytes

**The supervised session links zero C runtime bytes.** Of its 9,998
file-backed executable bytes, 9,870 are Blood-root output, 28 target glue,
52 explicit assembly and 48 vector alignment. This is a classification
of the **app ELF**, not a claim of 100% Blood or a complete board image.
It says nothing about the language of the SDK second stage that loaded it.

[Machine-readable ranges and hashes](elf-ledger.json) ·
[Generator](../../tooling/elf_ledger.py) ·
[Independent coverage checks](../../tests/elf_ledger_check.py)

| Variant | Blood roots | Glue | Assembly | Alignment | Total RX |
|---|---:|---:|---:|---:|---:|
| Original timed | 1,762 | 22 | 28 | 0 | 1,812 |
| Standalone reference | 1,770 | 20 | 28 | 244 | 2,062 |
| Guard | 1,850 | 20 | 28 | 164 | 2,062 |
| Claim | 2,034 | 20 | 28 | 236 | 2,318 |
| Timer | 2,570 | 20 | 28 | 212 | 2,830 |
| Supervised CPU | 164 | 28 | 52 | 26 | 270 |
| Clock | 1,830 | 28 | 52 | 152 | 2,062 |
| Watch | 4,126 | 28 | 52 | 160 | 4,366 |
| Pins | 1,866 | 28 | 52 | 116 | 2,062 |
| TX | 5,790 | 28 | 52 | 32 | 5,902 |
| Pace | 6,068 | 28 | 52 | 10 | 6,158 |
| Full supervised session | 9,870 | 28 | 52 | 48 | 9,998 |

The three other ledger columns (C runtime, vendor archives, unknown)
are zero in each of these twelve specific builds. These are **alternatives**,
not parts of a single executable. The USB preflight, bootloader, auxiliary
test programs, stack reservation, ELF metadata, flash packaging and immutable
ROM are outside this table. No source-line or symbol-count ratios are used.

## Reproduce

Use the [pinned tools](README.md) and a clean source tree. Each alphanumeric
tag must be new. These commands do not access hardware or the network:

```sh
set -euo pipefail
for tag in proof1 proof2; do
  python3 tooling/elf_ledger.py "$tag" --build "$BE" --check
  python3 tests/elf_ledger_check.py "$tag"
done
```

Omit `--build "$BE"` to read existing outputs, and `--check` to print JSON.
Each report pins the ELF and complete build manifest by SHA-256. Ranges
are [start, byte length, category], with absolute virtual start addresses.
The fresh build check is important: hashes are comparisons with a reviewed
baseline, not independent proof of authorship or toolchain integrity.

## Attribution rule

1. Start with each executable `PT_LOAD`, not the ELF's file length.
   Require a matching RX section, ordered link map, input object sections,
   symbol spans, lowered IR definitions and disassembled instruction bytes.
   Re-run LLVM linking, optimization, object generation and LLD linking.
   Reconstruct all six observed RISC-V relocation forms independently and
   compare every object instruction byte, including relocated operands.
2. Count the timed build's hand-written `entry.o` as assembly and the
   generated entry wrapper as glue. For later variants, classify each
   inline CSR instruction, instruction fence and explicit handoff JAL
   **inside** the compiled routines. Reconcile the mnemonics with optimized
   IR. A return or polling branch generated for a Blood root is not
   hand-written assembly.
3. Other target glue is the two LLVM volatile MMIO helpers (8 bytes),
   the SP materialization (4 bytes) and the vector address relocation
   pairs (8 bytes in standalone, 16 in supervised). Zero alignment before
   the direct trap vector is separate; no other holes are accepted.
4. **Blood-root output** means the remaining code of the verified
   Blood-derived routines after these exclusions. It includes register
   allocation, ABI prologues, branches and compiler optimization. It is
   not instruction-level source mapping or a claim that every instruction
   can be written in the current Blood frontend.

The independent test reads ELF32 program headers directly and walks
instruction widths without using the generator's section parser. It also
checks 19 malformed cases, including missing origins, altered relocated
bytes, indirect and direct targets, gaps and double-counts. Static target
checks do not prove dynamic paths, return-address integrity, MMIO behavior
or real hardware timing.

Two clean builds of each variant matched through the maps, optimized IR,
objects, manifests and ELFs. Independent REA artifact, ELF notes and native
exports inspection matched each ELF digest and RV32 little-endian identity.
REA checks identity and format, not source-language attribution.
