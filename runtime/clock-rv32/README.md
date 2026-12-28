# Clock and interrupt return from Blood source

This standalone RV32 test replaces the executable parts of the
[assembly reference](../entry.s) and its application wrapper. It does not
replace or install a bootloader. Use the [pinned compiler and LLVM tools](../../docs/firstlight/README.md#reproduce-it),
Unicorn and pyelftools. From the repository root, with a fresh lowercase
alphanumeric tag:

```sh
python3 -B tests/clock_sources.py "$BE" tick1
```

The [replay](../../tests/clock_sources.py) verifies the original ELF and
builds the new program twice. It checks the [ledger](ledger.json) and all
21 artifacts against both the recorded hashes and the independent build.
The original [11-case oracle](../../tests/runtime_rv32.py) runs on all three
ELFs. The separate station package marker keeps its overlay out of the old
clock package; the old link still produces the original 262-byte code span.

## Instruction ownership

| Source | Bytes in the new executable |
| --- | ---: |
| [Blood reset and interrupt setup](reset/main.blood) | 36 |
| [Application root and bounded wait](../main.blood) | 154 |
| [High and low cycle reads](cycle/counter.blood) | 12 |
| [Interrupt decision, mask and fault capture](irq/main.blood) | 32 |
| LLVM machine-interrupt ABI for that handler | 24 |
| **Instructions** | **258** |
| Non-executed alignment before the vector | 54 |
| **Executable span** | **312** |

The [Blood target pass](../../tooling/c6target/main.blood) selects register
reads and atomic bit operations from typed operands. The new reset sets
the stack before enabling interrupts and installs the direct vector at
`0x40800100`. Both counter functions read the CSR and return. No linker
input is an assembly file or C runtime. The [host build](../../tooling/clock_roots.py)
binds the sole terminal `Machine.resume()` to LLVM's machine-interrupt calling
convention. Removing that operation must fail. LLVM generates 10 bytes of
prologue, 10 of restore and the four-byte `mret`; these are not an additional
handwritten handler. The build checks the reset call, linked section bytes
and relocations. REA independently confirmed both ELF identities and the
32-bit little-endian RISC-V target.

The simulated CPU executes the high/low/high reads, but the test supplies
their values before the returns. It injects trap entry. The program handles
a machine timer by clearing just MTIE, restoring the interrupted registers
and executing `mret`. A store fault or unexpected external interrupt records
the cause and interrupted PC and parks instead. There is no physical timer
acknowledgement, hardware interrupt routing, watchdog service or claim
about elapsed wall time.
