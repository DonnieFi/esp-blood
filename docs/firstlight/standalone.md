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
2.1.4 and pyelftools 0.32. This comparison needs neither the vendor ROM
ELF nor a saved SDK build. Set `BE` to a **Git checkout**, not a source
archive: the [control builder](../../tooling/build-firstlight.py) checks
its commit and the digest of the upstream RV32 retargeter.

Version numbers alone are not enough. The [standalone builder](../../tooling/build-standalone.py)
compares the full `blood --version` output and exact LLVM/LLD version lines
against [the recorded tool banners](provenance.json). These include Blood
store vintage `#e480e909` and Debian LLVM/LLD 19.1.7. If a check fails,
inspect the **unversioned** commands on `PATH` before building again:

```sh
for tool in blood llvm-link opt llc llvm-mc ld.lld llvm-nm llvm-objdump; do
    command -v "$tool" && "$tool" --version
done
```

Run in Bash from the repository root with fresh output names:

```bash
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

## Guarded BOOT variant

[The Blood guard](../../firmware/firstlight-machine/guard.blood) runs before
any peripheral write. A previous program could have left the BOOT output
enable inverted or controlled by a peripheral. Clearing a software enable
bit alone would not guarantee that GPIO9 is an input.

With `--guard-boot`, the application body is inlined after three checks:

1. GPIO_ENABLE bit 9 is clear.
2. GPIO_FUNC9_OUT_SEL_CFG selects software output enable with no inversion.
3. IO_MUX_GPIO9 selects GPIO with sleep override and sleep output disabled.

On the first mismatch, park with status **3**. No write attempts to repair
an unknown configuration. This may reject power-on defaults. Refusal leaves
any pre-existing drive untouched. On acceptance, the original init configures
input enable and pull-up. The guard assumes stable registers and does not
detect pad hold, a concurrent writer or physical contention.

Register references: ESP-IDF v5.4.2 C6
[software enable](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/soc/esp32c6/register/soc/gpio_reg.h#L110-L135),
[enable source and inversion](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/soc/esp32c6/register/soc/gpio_reg.h#L5313-L5347)
and [mux fields](https://github.com/espressif/esp-idf/blob/f5c3654a1c2d2a01f7f67def7a0dc48e691f63c0/components/soc/esp32c6/register/soc/io_mux_reg.h#L12-L65).
These are register definitions, not evidence of the actual loader handoff.

```sh
python3 tooling/build-standalone.py "$BE" --guard-boot --name standalone-guard
python3 tests/guard_boot.py .local/standalone-guard/standalone.elf .local/standalone-a/standalone.elf
```

The [receiver](../../tests/guard_boot.py) varies enable, source, inversion,
mux and sleep fields (2 × 2 × 2 × 8 × 4). One combination ran a clear,
press and release. The other 255 returned 3 without a peripheral write.
Separate cases exercise a timeout followed by recovery and a clock fault.
The unguarded control fails the pre-write check as expected. This is a
field enumeration, not a physical success rate.

Guarded ELF SHA-256: `643c383df164e566fc617adc941139a9c7f9aed8e5e141c9cc61a7ede456de34`.
The guard consumes 80 bytes of alignment space: 2,062 total RX bytes,
including 164 bytes of zero fill. The seven inline instructions are unchanged.

### Tear property test

After building the guarded variant above, use Node 24+ and
`@anomaly/tear` 0.4.0. The [property](../../tests/guard.tear.test.mjs)
checks the recorded artifact and source hashes before using the
[RV32 receiver](../../tests/guard_property.py). Each case varies unrelated
register bits, runs a complete button cycle and then flips one of the eight
safety bits. The second run must park with status 3 before any MMIO write.

```sh
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
PBT_SEED=7309 node --test tests/guard.tear.test.mjs
```

Use `FIRSTLIGHT_ELF` to select another fresh artifact alongside its
`provenance.json`. With the unguarded control, Tear reduced the failure
to the generator inputs `[0, 0, 0, 0]` (not raw register values): a peripheral
write preceded qualification. The same replay passed on the guarded ELF.
That case is pinned. Use the printed `PBT_REPLAY` token on this test file
alone for future failures. No physical GPIO or flash is accessed.
