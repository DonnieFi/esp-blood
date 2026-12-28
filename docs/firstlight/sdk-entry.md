# From second-stage CPU entry to the First Light probe

**Offline simulation, not physical boot approval.** The original ESP-IDF
v5.5.7 bootloader is still in this experiment. The app does not link a
C runtime. The immutable ROM, clocks, flash controller, analog circuits,
power, GPIO signals and watchdog behavior are **not** executed hardware.

Use the [pinned SDK files](sdk-load.md), [tools](README.md) and a new
[session build](session.md). No serial port or physical flash is involved.

```sh
python3 tooling/build-supervised.py "$BE" --probe session --name supervised-session
python3 tests/sdk_entry.py "$IDF_BUILD" .local/supervised-session/supervised.elf
```

[The runner](../../tests/sdk_entry.py) enters the SDK at its packed entry
`0x4086b91a`, not the [post-init checkpoint](sdk-session.md). It checks
the three packed segments against the pinned ELF, poisons BSS, supplies a
synthetic ROM stack, and leaves initialization to the actual instructions.
Its entry SP of 0x4087c600 is **7,760 bytes lower** than in the
[separate ROM replay](rom.md#three-segment-sdk-comparison); these runs
must not be combined as though they were a continuous boot. The
[newer initialization run](rom.md#sdk-initialization-with-actual-rom-service-calls)
continues with the actual ROM call targets and inherited stack.
The initial cache state, 40 MHz XTAL record, simulated revision-zero part and
ROM addresses are fixture choices. The application is only in simulated
flash. There is one CPU and one emulator start; no PC change from the host.

## What ran

- The SDK requests [32 PMA and 14 PMP operations](regions.md), clears
  280 bytes of BSS, switches to 80 ticks/µs and rescales a synthetic cycle
  count from 16,384 to 32,768. The [model](../../tests/sdk_init.py)
  handles five exact C6 cycle instruction sites at their exceptions.
  These are arithmetic and control-flow checks, not measured frequencies.
- Early startup makes 1,089 MMIO accesses and 64 modeled ROM calls. Check
  the MMU clear, header map, six word loads and the SDK's one-byte speed
  override at `0x4086bd16` in its RAM copy (`0x20` → `0x2f`). The six
  allowed SPI transactions have fixed frames: identification, SFDP,
  resume, two status reads and write-disable. No erase, program or
  status-register write is modeled. A different chip or status could take
  a different path; the real SDK is **not** guaranteed read-only.
- The SDK asks the ROM to enable RTC stage 0 for 1,224,000 nominal slow
  ticks with RTC reset, clears the TG0 flashboot request, and sets SWD
  autofeed under its write key. Require the exact contexts and sequence.
  Preserve the clock selector, XTAL, SWD state and console routing in
  the app transcript. The remaining ROM effects, timer-group conditions,
  selector-zero division of the RTC hold and clock progression are
  assumptions, **not** physical register readbacks. In particular, the
  app's power/clock gate values and peripheral status are scripted inputs,
  not assurances supplied by SDK initialization.
- The SDK returns success at `0x4086b934`, checks the factory table and app,
  and jumps to `0x40800000`. The artificial-grant run reproduces the
  [same three decoded frames](sdk-session.md) with 14,838 checked reads,
  6,099 writes and 42,735 executed blocks in the app, including stack
  accesses. The deepest observed stack data access is 440 bytes. A second
  run preserves the duplicated XTAL record's ROM-log flag.

## Limits that matter before a board test

The [independent expiry model](watchdog.md#independent-deadline-experiment)
also shows why treating a configured timeout as unused time would be unsafe.
An ordinary run **does not issue the time grant**. With untouched mailbox
bytes the real Blood code returns 15 before pin takeover. Never install
a probe that trusts a test mailbox. A pending interrupt returns 8.
With TG1 flashboot set, even a synthetic grant returns 16 without starting
the pins. The common timer-group header documents bit 14 as set on reset;
the observed SDK request clears TG0, not TG1. Do not assume TG1's state
or clear an inherited watchdog to make this test pass.

The SDK takes its reset path for an incompatible chip in the bootloader
header or a wrong final app digest. Tests stop **before** reset. Missing
PLL-ready and a busy SPI controller remain in polling loops after 50,000
instructions. Both waits precede the observed RTC watchdog setup. The
instruction cap is a **test limit**, not a firmware timeout. An independent
reset path, real inherited watchdog budget, execution permissions, timing,
waveform and [recovery gate](boot-review.md) remain necessary. No reset
loop, cold restart, board state or visible light is established here.
