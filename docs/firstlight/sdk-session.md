# From the factory table to the supervised session

**One CPU, no physical board.** This extends the [post-init replay](sdk-handoff.md)
to the [whole supervised program](session.md). It still starts after
`bootloader_init`. The original second stage is the pinned ESP-IDF
v5.5.7 build, **not Blood**. Its ROM services and peripherals are modeled.

Run with the [saved SDK build](sdk-load.md) and a fresh session ELF:

```sh
python3 tooling/build-supervised.py "$BE" --probe session --name supervised-session
python3 tests/sdk_session.py "$IDF_BUILD" .local/supervised-session/supervised.elf
```

[The replay](../../tests/sdk_session.py) builds the test image twice
in memory, checks the ELF, descriptor, segment addresses and lengths,
padding, checksums and identity with a [separate parser](../../tests/app_frame.py),
then starts the SDK on its own stack. **It does not load the app ELF
into the CPU**. The SDK selects the factory partition, verifies and
copies the application and executes its own jump. The original test
checks all 64 KiB at entry, including untouched RAM. No host instruction
pointer change or injected exception occurs on the successful path.

| Observed | Value |
|---|---:|
| App RX / SRAM segment with word padding | 9,998 / 10,000 bytes |
| Framed test image, including both flash mappings | 65,648 bytes |
| Deepest observed app stack data access below stack top | 440 bytes |
| Post-handoff application MMIO writes | 719 |
| Requested RTC services | 3 |
| Decoded frames | off → on → off |

The observed stack access is neither the minimum SP nor a worst-case
bound. Hooks check the SDK mapping and jump, post-entry execution blocks,
app SRAM data accesses, the initial and restored app stack, MMIO
transcript and the final park. The SDK's LP reads and the app's scripted
clocks are separate inputs, not elapsed hardware time. The ELF digest is
in [session.md](session.md). Framed SHA-256:
`9d9798ccc4207e9f4042d104d068611bc2c6cfd273344ea9f4271d5ad66085e7`.

## Why this is not a boot approval

- **Ordinary modeled SDK handoff:** leave the simulated mailbox dirty.
  The app refuses with 15 before pin takeover. The successful case
  deliberately supplies synthetic evidence **before** any SDK instruction
  runs, outside the window loaded by the SDK. No real loader or board
  guarantee is inferred.
- **Negative controls:** ten malformed ELF fields and 36 damaged app
  frames are rejected by the independent checks. A separate table
  corruption and four image corruptions reach the SDK reset entry
  **without executing reset**. The fixture checks the exact SDK MMIO
  write address sets on these refusals, separately from app writes.
- **After the jump:** force a different trap mode before stack
  establishment, remove a clock gate or combine END with a TX error.
  Each stops at its own refusal boundary. In one additional trial,
  interrupt the lit transfer before polling. Supply synthetic cause,
  PC and value to the installed vector with a bad stack. The real
  handler preserves those three fields and parks without subsequent
  data access. Unicorn does not deliver a physical C6 exception.

Normal and optimized Python runs matched on separate builds. No
fixture is exported for installation. See [boot review](boot-review.md).
