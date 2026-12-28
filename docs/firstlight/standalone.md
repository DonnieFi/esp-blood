# First Light · standalone machine experiment

**RV32 SRAM simulation only. Do not flash.** Unlike the [timed reference](README.md),
this variant compiles the [reset sequence](../../firmware/firstlight-machine/main.blood),
the unchanged [application](../../firmware/firstlight/main.blood) and the
[fault path](../../firmware/firstlight-machine/fault.blood) as separate Blood
roots. The machine enters the application directly, without the reference's
22-byte generated entry wrapper. Both stop loops come from Blood.

## What still isn't Blood?

The [target extension](../../firmware/firstlight-machine/target.ll) lowers
volatile word I/O and stack setup through LLVM. It also contains **seven
explicit RV32 instructions**: three to mask interrupts and install the direct
vector, one to transfer control, and three to retain cause, PC and trap value
in registers. Blood 0.0.25 does not expose these as public language primitives.
One object is not the same as one language.

A normal call from reset saved the return address through the uninitialized
stack in a compiler experiment. The explicit handoff is specific to this
non-returning entry and has no live values after it. The builder checks the
emitted instructions through the return loop and rejects unexpected opcodes
in the application. Do not use this as a general calling convention.

## Reproduce

Use the [pinned toolchain](../../README.md#build-without-flashing), Unicorn
2.1.4 and pyelftools 0.32. Run from the repo root with fresh output names:

```sh
python3 tooling/build-firstlight.py "$BE" --name firstlight-control
python3 tooling/build-standalone.py "$BE" --name standalone-a
python3 tooling/build-standalone.py "$BE" --name standalone-b
cmp .local/standalone-{a,b}/standalone.elf
cmp .local/standalone-{a,b}/provenance.json
python3 tests/standalone.py .local/standalone-a/standalone.elf .local/firstlight-control/firstlight.elf
```

The [builder](../../tooling/build-standalone.py) accepts one user shard per
root plus the target extension. It records the three original Blood symbols,
hashes, link trace, map, symbols and disassembly under the chosen directory.
Only `machine.o` enters the linker. No linked C runtime, ROM services, SDK,
separate assembly object or radio code.

| Executable region | Bytes |
|---|---:|
| Reset through return park | 30 |
| LLVM volatile read and write helpers | 8 |
| Application and helpers | 1,766 |
| Zero fill to align the direct vector | 244 |
| Fault capture and park | 14 |
| **Total RX** | **2,062** |

The seven explicit instructions occupy 28 bytes **within** the reset and
fault rows. The total includes alignment, not the separate 16 KiB stack.
ELF SHA-256: `f66c788164a81e0a8d9af1c7056cfa0f7bea52c87a8916ebef22916833a3a57f`.

The [simulator checks](../../tests/standalone.py) compare all nine timed
traces with the pinned reference and run the existing debounce, dirty-stack
and two injected trap checks. Three negative controls break the first mask,
the trap record and the vector at return. A failure must be rejected for
the intended reason.

The model supplies clocks and trap state. It does not prove automatic C6
trap delivery, pad safety, watchdog deadlines, recovery or physical light.
The [hardware gate](boot-review.md) remains closed.
