# The C6 proof of concept, from Blood source

> This page describes the offline control. See [the separate instrumented run on a physical ESP32-C6](physical-pair.md).

**Offline.** The fixed [Flight loader](flight.md) and [Duet application](duet.md)
now have Blood source for **25,682 of 25,682 instruction bytes**. The new
build keeps their machine instructions identical. The change is that the
program now says which CPU operations, addresses and fault actions it wants.

This requires [our C6 target pass](../../tooling/c6target/main.blood) and LLVM.
It is not a stock Blood build, a claim that every instruction was executed
during testing, or a measurement of the installed node. The immutable boot
ROM, vendor radio, host tools, ELF metadata, constant data and alignment
are not application instructions. No hardware Wi-Fi connection, physical
watchdog timing or [installation approval](boot-review.md) follows from this.

## What changed

The [previous pass](c6.md) accounted for every byte, but still supplied
106 instruction bytes outside the Flight and Duet source programs:

| Instruction source | Flight | Duet | Both |
| --- | ---: | ---: | ---: |
| Application and startup functions | 664 | 24,748 | 25,412 |
| Blood standard library | 0 | 132 | 132 |
| Blood volatile access and clearing | 8 | 24 | 32 |
| Typed C6 operations and direct startup call | 40 | 36 | 76 |
| Blood vector and stack operands | 12 | 12 | 24 |
| Blood fault assertions | 0 | 6 | 6 |
| **Instructions** | **724** | **24,958** | **25,682** |
| Alignment, excluded above | 58 | 150 | 208 |
| Executable section span | 782 | 25,108 | 25,890 |

- [Reset](../../firmware/c6boot/entry/main.blood) selects the interrupt mask,
  fence, trap installation and readback, workspace clear, stack and application
  call. The [trap](../../firmware/c6boot/trap/fault.blood) specifies three
  CSR reads and the destination registers before parking. First Light's
  [interrupt checks](../../firmware/c6boot/session/cpu.blood) use the same
  CPU service and layout constants. Flight's synchronization request is now
  a typed instruction fence.
- Blood's target pass lowers these operations to LLVM register intrinsics
  and RISC-V machine instructions. The [access pass](../../tooling/c6isel/main.blood)
  supplies volatility for [Blood pointer operations](../../firmware/sram_bus/main.blood).
  The target still needs CPU-specific knowledge. It does not supply an
  independent startup program.
- Three [failed assertions](../../firmware/c6boot/failures/main.blood)
  compile to three two-byte traps in each program that needs these hooks.
  The [ABI binding](../../tooling/c6failure_abi.py) keeps their compiler-produced
  bodies. The build scripts handle calling conventions, symbol export, pointer
  casts and layout. No linked C runtime, vendor archive, handwritten assembly,
  separately generated executable helper body or unknown instruction bytes
  remain in these 17 builds.

## Reproduce

Use the [Duet tools](duet.md#reproduce-all-three-versions), including Blood
0.0.25, LLVM/LLD 19.1.7, the pinned local blood-esp checkout (commit
`39098ca`), GNU patch and the unmodified C6 rev0 ROM ELF. The command
requires a fresh lowercase alphanumeric tag. It opens no port and creates
no flash image.

```sh
bash tooling/check-c6roots.sh example1 "$BE" "$ROM_ELF"
```

The [build](../../tooling/build_c6roots.py) runs twice. The [checker](../../tooling/c6roots_ledger.py)
replays target selection and linking, checks sections, relocations, symbols,
trap addresses, stack reservations, operands and instruction bytes, and
compares each result with the [per-program ledger](c6-roots.json). The
replay compares 355 artifacts, including both sets of 17 ELFs. A
[separate build](../../tests/c6_operand.py) changes the mask, operation,
vector, stack, CSR and register in temporary Blood sources: exactly five
instructions change and the build rejects the result. That variant never runs.

## Results and limits

- Flight, Duet, [Wake](wake.md) and 13 First Light profiles have the same
  loadable bytes, permissions, addresses, disassembly and symbol listings
  as their original controls. ELF container hashes may differ. REA 7.2.0
  independently identified the 17 reviewed ELFs by SHA-256, architecture,
  word size and byte order. It does not determine their source language.
- The [RV32 replay](../../tests/c6roots.py) starts at the original ROM for
  the network chain. Two RAM fills each yield both guest transfers,
  seven frames, eight polls and 3,147 slot operations. Per fill the loader
  refuses 17 faults, and Duet stops on the five affected turns. Two changes
  after the loader's last read are caught only by the observer, not by Blood.
- First Light's supervised session has 9,950 instruction bytes and 48 bytes
  of alignment. The separate 11,046-instruction-byte Owned app completes
  eight clear/colour/clear traces with a **modeled inactive watchdog** and no
  grant mailbox. These are separate programs, not additive firmware totals.
- The [service tests](../../tests/c6_services_rv32.py) boot Wake twice from
  ROM. Its nine Wi-Fi-facing calls and four lab controls handle DHCP, UDP
  and ARP over simulated SRAM; six early failures stop before transmitting.
- The [RAM NOR probe](../../runtime/store-rv32/README.md) is the one changed
  executable: 3,944 → 3,818 bytes. The Blood startup, fault hooks and
  [bounded copy](../../firmware/c6boot/copy/main.blood) use the original
  A/B policy and 336-byte format. Tests cover the save, interrupted commit,
  recovery and retry snapshots; copy sizes 0, 336 and 337; and 20 write
  budgets for each combination of target slot and sequence rollover. The
  original exhaustive CPU-cut results belong to the old build. This is not
  a physical flash driver and uses no pairing state.
