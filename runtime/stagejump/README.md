# First Light · CPU handoff in simulated SRAM

The [Blood launcher](main.blood) takes the successful path from the
[checked copy](../stagecopy/README.md) into the [standalone application](../../docs/firstlight/takeover.md).
Unlike the copy-only test, this run never asks the host to set the application
PC. **It is not a flash bootloader.**

1. Require a 2,318-byte payload. Copy and compare all 580 words, including
   two zero padding bytes. Invalid descriptors return 1; readback errors
   return 2. Neither failure reaches the application.
2. Execute [one inline RV32 instruction](sync.ll) to synchronize instruction
   fetch, then call a fixed linker symbol, not a descriptor-supplied address.
   A return from reset is unexpected (status 3), not a recovery mechanism.
3. The [test](../../tests/stagejump_rv32.py) observes the following four
   consecutive PCs in a single emulator run. The application resets its
   stack, takes over GPIO9 in the simulated register model and produces
   three decoded frames: clear, press, release.

| PC | Instruction or event |
|---|---|
| `0x40820156` | `fence.i` |
| `0x4082015a` | `auipc` |
| `0x4082015e` | `jalr` |
| `0x40800000` | First Light reset entry |

**Trust boundary.** The host pins the input ELF by SHA-256 and supplies
a read-only descriptor and source, a stack and a return address. After
the fence, the host checks every staged byte independently and changes
the first destination page from read/write to read/execute. Readback
alone cannot authenticate a source. The instruction trace does not
prove cache behaviour on silicon.

Nine invalid layouts and four readback faults stop in the simulated
firmware. Four more cases are rejected by the **test harness**: altered
source, corruption after readback, missing fence and wrong jump target.

## Reproduce

Use the [standalone dependencies](../../docs/firstlight/standalone.md#reproduce).
Run from the repo root with a fresh output name:

```sh
python3 tooling/build-standalone.py "$BE" --claim-boot --name standalone-jump-input
python3 tests/stagejump_rv32.py "$BE" .local/standalone-jump-input/standalone.elf
```

Two builds produced identical 366-byte transfer text (SHA-256
`61a219e0649b37ca1631af01cc4ea578a6eedb1938dba5a1213d174ea12681b0`).
The original 296 bytes are unchanged: 288 compiled from Blood and 8
from LLVM volatile word helpers. The launcher adds 66 bytes compiled
from Blood and 4 bytes of inline assembly. No C object is linked.
This count excludes the application and is not a full-loader size comparison.

ROM entry, flash access, image format and trust policy, clock and watchdog
state, memory protection and recovery still require independent proof.
No board or installed bootloader was changed.
