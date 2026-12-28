# Can the entire C6 firmware be Blood?

**Decision: pursue a C-runtime-free application first. Do not claim a
100% Blood flash image.** A language boundary is not a safety boundary:
keep a proven component until the replacement demonstrates at least the
same startup, fault, timing and recovery behavior.

## Decide what is being counted

| Claim | Evidence and decision |
| --- | --- |
| Blood application | The USB preflight and [native10 node](https://github.com/DonnieFi/openclaw-esp-blood/blob/80265a22a4350fa761125abe633f59639c2b9d52/README.md) ran on a C6. They use C/assembly platform services. The node is not the old C application calling a Blood effect. |
| No C runtime linked | [First Light](../docs/firstlight/README.md) demonstrates this in SRAM simulation. Its hand-written startup/MMIO assembly and generated entry wrapper are still executable. This timed ELF is not a boot image. |
| All instructions in a standalone program have Blood source | [17 offline builds](../docs/firstlight/c6-roots.md), including Flight and Duet (25,682 instruction bytes combined), use explicit Blood CPU operations, addresses and faults. The custom Blood target pass and LLVM are still required. |
| Return from a timer interrupt | The [standalone clock](clock-rv32/README.md) executes a machine-mode interrupt return in RV32 simulation. The Blood source requests the return; LLVM generates the register saves, restores and `mret`. Counter values and trap entry are modeled. |
| Run queue and watchdog policy with Blood callbacks | [Two service builds](service-rv32/README.md) exercise finite buffer ownership and progress checks. The simulator supplies input words. No platform scheduler, general heap, watchdog hardware or vendor callback is replaced on the board. |
| Every executable part we put in flash authored in Blood | **Not demonstrated.** This includes the mutable second-stage bootloader, all app code, static libraries, assembly and generated executable glue. A partition table, header or checksum is data. Host tools do not run on the device, but any code they insert does. |
| Only Blood executes from reset | **No.** The immutable silicon boot ROM runs before anything stored in external flash. Report any ROM services separately, even when no ROM implementation bytes are in the app. |

## What would change the decision?

1. **Offline, radio off.** Require compiler-supported reset/CSR, volatile
   MMIO, ordering and interrupt return semantics. Until then a tiny reviewed
   [assembly boundary](entry.s) is preferable to pretending hardware accesses
   are ordinary loads and stores. Prove a valid stack before any call and
   fault capture without the stack. Match the loader contract, clock
   readiness, memory permissions and watchdog progress limits. See the
   [boot no-go](../docs/firstlight/boot-review.md).
2. **Replace one service at a time.** The [clock and trap probe](README.md)
   runs RV32 code with injected counters and trap entry. The [store](store/README.md)
   tests interrupted writes on the host and in an [RV32 probe](store-rv32/README.md).
   The [queue](queue/README.md) models ownership and task handoff, not preemption.
   In the [native16 node](https://github.com/DonnieFi/openclaw-esp-blood/tree/a40f5226878f4ca6f0876a310de184cba5dd30f8/candidates/native16),
   the Blood store runs inside the signed node simulation over raw RAM slots.
   That is not a physical flash backend or a complete replacement runtime.
3. **Wi-Fi.** The [frame mock and inventory](frames/README.md) identify 12
   vendor archive inputs, not 12 known linked contributions. A Blood adapter
   would still call vendor code. Do not count a mock as a working radio.
   Keep the supported radio and calibration path until a documented, usable
   replacement exists and is independently qualified. A wired or simulated
   transport is a different product configuration.
4. **Boot.** Leave the installed loader and recovery path alone. A replacement
   would need its own compatibility and integrity review, tested recovery
   independent of application startup and a separately authorized spare-board
   plan. Changing the loader adds risk without making the node logic more
   Blood. Never change security fuses for a language demonstration.

## Evidence required for any stronger claim

Freeze tool and input hashes. Rebuild twice. Account for every executable
range using the link trace, map, symbols, disassembly and object provenance;
include generated intrinsics, archive members and indirect ROM calls.
A symbol-name search or an empty undefined-symbol list alone cannot prove
language origin. Independently inspect the actual bootloader and packed app
layout. If an executable byte cannot be attributed, leave the claim open.
A hardware claim also requires an operator-present cold start, observed pin
behavior and verified recovery. No experiment here is approval to flash.
