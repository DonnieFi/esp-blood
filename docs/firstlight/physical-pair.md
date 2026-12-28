# Flight → Duet on a physical ESP32-C6

**28 December 2026 · Reil Industrial Blue Eyes · one attended RAM run (FD2).**

Flight started Duet on the board. The two peers exchanged seven frames through shared SRAM on one RISC-V core. The chip returned both complete UDP frames over USB. **No over-the-air traffic, Gateway, flash write or installed bootloader replacement was involved.**

[Compare the three variants](../variants.md) · [Original source ledger](c6-roots.md) · [Duet’s protocol](duet.md)

## What came back

The ROM’s acknowledgement proves an upload, **not** execution. Of the 210 bytes received, 14 were the ROM acknowledgement and **196 came from our code**. Every record after the acknowledgement carried the same fresh eight-byte run tag, checked against this upload. The tag distinguishes runs; it is not a cryptographic attestation.

| USB record | Bytes | What it tells us |
| --- | ---: | --- |
| ROM | 14 | The downloader accepted the entry request. |
| F | 20 | Flight reached its entry marker. The header held CRC-32 `0x97af577b`. |
| C | 20 | Flight passed its layout, CRC, copy and readback checks. The first word at the destination was `0x30047073`. |
| D | 20 | Duet reached startup with the shared turn counter at zero. |
| I, O | 58 each | Both released slots yielded a 46-byte Ethernet frame. IPv4 and UDP checksums recomputed correctly. The four-byte payloads were `PING` and `PONG`, with source and destination reversed. |
| Z | 20 | [Duet](../../runtime/duet/main.blood) returned success, at turn seven with seven sends. |

The final two frames were read from the actual slots, not supplied by the USB host. The first five frames were checked by the program’s state and counters, **not** captured separately. The [two endpoints](duet.md) and their time inputs are local to this test.

## Which build was that?

The [offline pair](c6-roots.md) is the control, **not the hardware binary**. The hardware build started from `f7ff8dc` and staged the following changes:

- Both entry routines requested and checked vectored mode (`mtvec = VECTOR | 1`). Readbacks were `0x40860301` and `0x40806201`. Flight’s stack moved below the ROM download buffers.
- Three Blood wrappers reported entry, handoff and application results through the existing USB FIFO. Flight’s CRC covered the Duet payload, **not** these separately loaded observers. The wrappers checked the interrupt mask, vector and tag before reporting.
- Interrupts stayed masked. Synchronous faults enter the trap handler at the base address; the test did not provide a vectored interrupt table. This is not an interrupt-ready startup path.
- Duet’s 25,108-byte text section differed from the control at only four byte offsets: 18, 61, 62 and 63 (vector and entry call). Its 14 constant bytes were unchanged. Flight checked the CRC of the updated payload.

| Linked instruction bytes | Flight | Duet | Total |
| --- | ---: | ---: | ---: |
| Core, including startup | 724 | 24,958 | **25,682** |
| Test-only USB reporting | 1,168 | 888 | **2,056** |
| **From Blood source** | **1,892** | **25,846** | **27,738** |
| Alignment, excluded | 58 | 150 | 208 |

The transfer was **28,028 bytes** including alignment, constants, the header, run tag and transport padding. This is not a count of executed instructions. Both links used the [custom C6 target pass](../../tooling/c6target/main.blood) and LLVM 19.1.7. Host build tools and factory ROM are outside the count.

### Calls and libraries

Neither ELF had undefined imports, dynamic linking, C runtime objects, handwritten assembly or vendor libraries. The static check decoded 9,621 instruction sites in the function ranges. All **1,500** branch and jump targets resolved inside the pair, including the one transfer from Flight to Duet. The remaining **103** control transfers were returns through the return-address register. No explicit ROM call or system call was found. The 23 function endings that call a non-returning assertion hook lead to one of three [Blood faults](../../firmware/c6boot/failures/main.blood). This is static analysis, not a dynamic trace or a guarantee against a corrupted return address.

The names `memcpy` and `memset` do not imply libc: the [build](../../tooling/build-network.py) binds them to Blood’s [copy and fill loops](../../runtime/moves/moves.blood). Likewise, the [register accesses](../../firmware/sram_bus/main.blood) and CPU operations are compiled into this code. The chip still supplies ROM entry, SRAM and USB hardware.

## Trial record

Two builds matched byte for byte for both ELFs and all four staged files. Hashes below identify the instrumented run. The USB capture hash includes the ROM acknowledgement and run-specific tag.

| Artifact | SHA-256 |
| --- | --- |
| Flight ELF | `f980f112560418fdbde4a9a0b49356bdd7acc2ef16c8da18805751df3d208470` |
| Duet ELF | `4e040b445edb1cad3ee97dd99b07252a5807626141cb7e326098d7785569e12a` |
| Duet capsule before the tag | `06d430bfece0ada4d68064401da32acb6213eba517b88cdb8cab48c5ce3459f4` |
| 210-byte capture | `3f7fcf9adf5c4ceaea704604877818b01399065e03bf56e3bb6fcbbb12674a02` |

Before the run, two full 4 MiB reads matched the saved native10 reference. After a manual reset the installed native10 node reconnected and reported Wi-Fi station mode. **That connection belongs to native10, not Flight or Duet.**

An [earlier RAM attempt](../variants.md#what-happened-on-the-board) had no application receipt. Several things changed before FD2, so this result does not identify the earlier failure. It also does not prove flash boot, watchdog endurance or a Wi-Fi stack running under Flight. The repository includes the offline controls. This report identifies the separate instrumented build; it does not include a ready-to-load image or a hardware upload tool.
