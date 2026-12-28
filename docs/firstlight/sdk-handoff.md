# From factory selection to First Light in one RV32 execution

**Post-init simulation. Not a cold boot.** Use the same pinned ESP-IDF
v5.5.7 and app build as [the verified-load test](sdk-load.md):

```sh
python3 tests/sdk_handoff.py "$IDF_BUILD" .local/standalone-timer/standalone.elf
```

[The test](../../tests/sdk_handoff.py) starts at `0x4086b934` inside
`call_start_cpu0`, immediately **after** the SDK's early initialization
success check, with the caller's stack frame reserved. It does not run
ROM reset or `bootloader_init`. This is a different test from calling the
verifier with a supplied partition: here the slot argument is absent.

The SDK reads the pinned partition table through the modeled MMU and
checks its legacy MD5 checksum. It selects factory, loads and verifies
the application (including both XOR and SHA-256), replaces the stale
mappings and executes its own `jalr` at `0x4086fc6a`. The test observes
the target, return address, distinct SDK stack, first 64 KiB of SRAM,
cache bus state and final translations:

| MMU entry | Physical page | Purpose |
|---:|---:|---|
| 0 | 1 | Descriptor |
| 1 | 2 | RX identity |
| 255 | 1 | [SDK alias for boot partition discovery](https://github.com/espressif/esp-idf/blob/v5.5.7/components/bootloader_support/src/bootloader_utility.c#L1086-L1093) |

Two mapped image segments, three page-table entries. The CPU reaches
`0x40800000` with no host jump, app reload or supplied app stack.
The same execution reaches the actual timer and button logic. The receiver
checks every pulse and both colours for **off → on → off**, at the
expected press and release sample numbers.

## Faults and limits

- A damaged partition checksum, app magic, XOR or appended digest leads
  to the SDK reset function before app entry. The emulator stops there;
  it does not reset anything.
- Missing analog I²C clock reaches the original SDK assertion in cleanup.
- Missing timer bus clock or failed GPIO9 takeover readback **after**
  the jump parks Blood with status 5 or 4, without starting LED output.

ROM and hardware models from [verified load](sdk-load.md) still apply.
The table checksum uses a standard library implementation. The chip size,
analog clock, immediate analog operations, cache-bus readback and all
[timer](timer.md), [GPIO](takeover.md) and RMT inputs are synthetic.
CPU continuity does not imply that SDK initialization established those
conditions, that cache timing is correct or that a pixel actually lit.
Watchdog time, strap behavior and [operator recovery](boot-review.md)
remain separate requirements. This does not replace the bootloader.
