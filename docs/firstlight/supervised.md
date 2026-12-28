# Supervised First Light · machine entry

A separate **simulation-only** program. This stage inspects inherited
CPU and interrupt-controller state; it does not initialize LEDs, enable
interrupts, or alter the [previous timer fixture](timer.md).

## Build and replay

Use the pinned [standalone tools](standalone.md#reproduce), pyelftools
0.32 and Unicorn 2.1.4. A new output name must be used for each build.

```sh
python3 tooling/build-supervised.py "$BE" --probe cpu --name supervised-cpu
python3 tests/supervised_cpu.py .local/supervised-cpu/supervised.elf
```

[The builder](../../tooling/build-supervised.py) copies the shared sources
and exactly one [probe entry](../../firmware/supervised/probes/cpu.blood)
into an empty build directory. Only application shards, the existing
[stackless trap](../../firmware/firstlight-machine/fault.blood) and two
target extensions are linked. No SDK, vendor archive, C object or
generated host entry is linked. The linker trace must be exactly
`machine.o`; the object and ELF must have no undefined symbols.

The CPU ELF SHA-256 is
`2d33fdfdd063c6b104d73c7c783d240bd96d8f5c5c83d6078a0f32ba32ac26e4`.
Two fresh builds matched including object, map, IR and manifest. REA
independently identified the ELF as little-endian RV32.

## What the instructions do

- [Reset](../../firmware/supervised/reset.blood) clears global machine
  interrupt enable first, clears `mie`, executes `fence.i`, installs
  a 256-byte aligned direct vector and checks the complete `mtvec`
  including mode. A mismatch loops without stack, MMIO or retry. Only
  then is the private stack established. An app-side fence cannot fix
  an invalid fetch **before** the fence.
- [Blood](../../firmware/supervised/cpu.blood) checks `mstatus.MIE`,
  `mie`, `mtvec`, `mip`, both machine [PLIC enable and pending](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/plic_reg.h)
  and all three [interrupt matrix status words](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/interrupt_matrix_reg.h#L940-L968).
  The probe returns 8 or 9 on first or second refusal. It never clears
  another owner's pending sources. Two quiet snapshots return 0.
- [Machine support](../../firmware/firstlight-machine/target.ll) and
  [CSR readback](../../firmware/supervised/control.ll) contain explicit
  RV32 operations and LLVM I/O/stack glue. These are **not pure Blood**.
  The builder checks exact startup and fault instructions and rejects
  unexpected inline operations.

[The RV32 tests](../../tests/supervised_cpu.py) cover all 320 single-bit
controller changes, four actual CSR changes, two wrong vectors, three
externally modeled pending inputs and two injected traps. Unicorn ignores
host writes to machine pending bits; the three external cases supply the
sampled CSR result before the comparison. Simulated faults enter the
installed vector with invalid SP; three reads preserve cause, PC and value
in registers and park without memory access. No automatic recovery follows.

The [two-clock probe](dual-clock.md) reuses this entry.

## What must still be established

The [C6 SDK uses vectored mode](https://github.com/espressif/esp-idf/blob/v5.5.7/components/riscv/include/esp_private/interrupt_plic.h).
It is not evidence for direct-mode acceptance or synchronous exception
delivery. A real handoff must establish safe register access and executable
SRAM **before** the first instruction. No proof here covers NMI, a later
interrupt assertion, stalled MMIO, silicon cache behavior, active watchdog
deadlines or reset-loop recovery. The [physical gate](boot-review.md) stands.
