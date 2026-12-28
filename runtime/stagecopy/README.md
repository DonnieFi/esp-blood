# First Light · one segment in simulated SRAM

**This is a copy routine, not a bootloader.** It cannot parse or boot an ESP
image. There is no flash input, hardware command, persistent change or
transfer of control in [the Blood routine](main.blood).

The experiment starts with a synthetic descriptor and an immutable source
that the caller has already vetted. The source contains the 2,318 RX bytes
from the [GPIO9 takeover](../../docs/firstlight/takeover.md) ELF, with two
zero padding bytes for word access. The simulated caller supplies the
stack, return address, source and memory permissions.

1. Require fixed, disjoint source and destination windows, the expected
   entry address and a nonzero even length equal to the supplied extent.
   Limit the copy to 48 KiB before rounding. Reject nonzero tail padding.
2. Copy each word, then compare **all** destination words with the source.
   Return 0 for equality, 1 for invalid geometry, 2 for failed comparison.
   A failed comparison leaves untrusted bytes in non-executable memory.
3. Only the [test harness](../../tests/stagecopy_rv32.py) checks the
   pinned ELF hash, compares the entire staged region independently,
   changes permissions and supplies the application PC. It runs the same
   emulated CPU, without loading the program a second time.

Readback is not authentication. It assumes the source and descriptor
cannot change. An actual loader still needs a ROM-compatible entry, safe
clocks and watchdogs, flash access, partition and image validation,
integrity and security policy, instruction synchronization, a validated
handoff and independently tested recovery. No change to the installed
loader is part of this experiment.

## Reproduce

Use [the standalone dependencies](../../docs/firstlight/standalone.md#reproduce).
From the repo root with a fresh output name:

```sh
python3 tooling/build-standalone.py "$BE" --claim-boot --name standalone-copy-input
python3 tests/stagecopy_rv32.py "$BE" .local/standalone-copy-input/standalone.elf
```

The button trace produced three frames: clear, press, release. Separate
non-executing cases cover four permitted size boundaries, 14 malformed
descriptors or layouts, and four corrupted readbacks (first, middle, last
payload byte and final padding byte). Tested under normal and optimized
Python. Two builds produced identical RV32 text: 288 bytes for the Blood
function plus 8 for the LLVM volatile word operations, with no C runtime or
inline assembly in this helper. Text SHA-256:
`075bd23d88098470d4ddaa04870d75e87db323fa2798f67457c74b6f5041dd60`.

## What is still on the board?

The [saved loader reference](../../docs/firstlight/loader-reference.md) is
an ESP-IDF v5.5.7 second stage, **not** this routine. Its 22,064-byte file
includes 12,886 function bytes in `.iram_loader.text` and 3,224 in
`.iram.text`, plus 16 bytes of executable-section fill and 5,938 other
bytes. The two executable ranges match the saved binary. The map attributes
all 124 distinct function ranges (16,110 bytes) to 34 C archive members.
Count aliases once. This is object attribution, not pure language attribution:
C objects can include inline assembly and calls to silicon ROM.

Comparing the copy routine's size to the full loader would not establish
a size saving. No complete replacement exists yet.
