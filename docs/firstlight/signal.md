# First Light · Signal: observe the boot handoff over USB

**Physical rollback verified. Signal execution inconclusive.** The earlier
[RTC witness](witness.md) leaves a number in a register. This separate
[Blood entry](../../firmware/supervised/probes/signal.blood) instead tries
to submit a single 52-byte line to the C6 USB Serial/JTAG endpoint. It is
a measurement candidate, **not** the button-and-light application. There
is no LED, GPIO, wireless, storage, timer UPDATE or watchdog write.

## What has actually run

On 28 December 2026, with an operator present, manual ROM download entry
on Blue Eyes was followed by **one** standard 46-byte SYNC request and
exactly **eight** expected replies (112 bytes). The previous USB handle
had closed during reset; the banner alone would have been inconclusive.
After a manual RESET with BOOT released, the original paired Blood node
reconnected with a new connection timestamp. No stub, RAM image,
flash operation, pairing change or bootloader change was requested.
This established a way into the ROM independent of the app. That first
rehearsal was not a write/restore test.

### Separate, operator-approved physical trial · 28 December 2026

1. Confirmed the same C6FH4 rev 0.2 and 4 MiB capacity, ROM identity,
   security profile and exclusive port. Two fresh private reads matched
   byte for byte and by SHA-256, including the pinned loader, partition
   table, native10 app and saved-session structure.
2. Wrote **only** the 17 app sectors described below. The 65,648-byte
   framed image had SHA-256
   `3adbc30393045a28f2e2387cbe9ccb3b1ce4b6b4f5351126f0f95ee9ed1500e5`.
   Preserved the 3,984 adjacent bytes. Compared the complete 4 MiB
   against the expected state before releasing the board for one attempt.
3. The operator reset the board with BOOT released, then returned it
   to download mode. The receive-only listener opened on the matching
   device **after USB re-enumeration** and received **zero bytes** before
   disconnection, not even a boot banner. The operator reported red pixels
   in the recovery interval. There is no matching transmission in the
   capture and no LED operation in Signal. The original app begins its
   BOOT pattern in red; a retained frame is possible, not established.
4. Reconfirmed the complete expected trial contents before restoring
   the same 17 sectors from the original reference. Compared all
   **4,194,304 bytes** and the digest against both fresh reads before
   normal boot. The two writes were each issued once. No bootloader,
   table, pairing or configuration change or eFuse programming was requested.
5. After the operator's final RESET, the **same pairing** reconnected
   with a new connection timestamp. The Gateway recorded 336 seconds
   between its disconnect and reconnect events, not a CPU timing result.

**Conclusion:** The app-only return path worked for this trial. Zero bytes
cannot distinguish a missed USB window, a firmware refusal, a fault or a
failure to enter the app. No watchdog value, CPU handoff or LED behavior
is proved by the capture. Do not repeat this trial unchanged. First
establish that the *same* capture path can receive early boot traffic or
design a different observation that survives USB re-enumeration.

## What a received record could tell us

The intended measurement is on the installed SDK boot path, not the
USB download path. Compare actual reset flag, watchdog configuration,
stage-0 hold and the two inherited 48-bit timer buffers with the
[SDK observations](witness.md). Buffer 1 precedes buffer 0. Both are
read twice; **neither is the watchdog start time**. Equal, zero, or
decreasing values are useful observations too. The register readback
does not measure watchdog time remaining, oscillator accuracy, the
effective hold or whether the next reset is guaranteed.

The unchanged stackless entry masks CPU interrupts, checks its trap
vector and installs the stack. The app checks for a quiet system, the
existing clock profile, reset cause 1 (either core flag), no selected
reset conflicts, a locked RTC watchdog and stable observations. A
non-power-on cause does not submit another record. If observations or
the second interrupt check fail, it stops before writing. The only
application MMIO writes allowed by the trace are the bytes followed
by one flush request. See the [one-shot USB assumptions](beacon.md):
in particular, a drained FIFO, a single writer and visible cursor
updates. A refusal during transmission may leave a fragment. No retries.
All outcomes park without a feed. A subsequent watchdog reset and
repeated entry remain possible. A missing line is **inconclusive**.

A line is `FL2:` plus fixed-width uppercase hex and one LF:

| Field | Hex digits |
| --- | ---: |
| Reset low six bits, including core flag | 2 |
| Delay selector | 1 |
| RTC watchdog CONFIG0, stage-0 hold | 8 each |
| RTC BUF1, BUF0 | 12 each |
| CRC-16/CCITT-FALSE of the previous 47 ASCII bytes | 4 |

Check one raw capture, starting before boot and ending at the LF:

```sh
python3 tooling/firstlight_signal.py < capture.txt
```

No terminal translations, timestamps or stitched fragments. The decoder
reads at most 8,193 bytes and accepts a single intact record in at most
8 KiB. It rejects repeated recognized boot banners, multiple markers,
truncation, a bad checksum and trailing data. A CRC is not a freshness
check. Record reset boundaries and host receipt times separately; a
delayed or missed USB enumeration must not be mistaken for a hang.

## Reproduce without a device

Use the [pinned toolchain](standalone.md#reproduce), esptool 5.7.0,
the matching SDK build and the original native10 **app build**, never
a flash dump. Use fresh output names. These scripts do not open a
serial device or export a flash image.

```sh
python3 -B tooling/firstlight_signal.py --verify signal1 --build "$BE"
python3 -B tooling/firstlight_signal.py --verify signal2 --build "$BE"
elf=.local/supervised-signal-signal1/supervised.elf
cmp "$elf" .local/supervised-signal-signal2/supervised.elf
python3 -B tests/signal_rv32.py "$elf"
python3 -B tests/signal_slot.py "$IDF_BUILD" "$elf" "$NATIVE10_APP"
```

* The [ledger](signal.json) and independent LLVM replay account for
  1,806 executable-section bytes: 1,606 Blood-root, 28 glue, 52 explicit
  assembly and 120 alignment. No linked C runtime, vendor or unknown
  bytes in this application. The SDK and immutable ROM are separate.
  REA identified the same 32-bit little-endian RISC-V ELF. Compared
  with the [witness](witness.json), this is 360 more Blood-root bytes
  and 104 fewer alignment bytes. Glue and assembly are unchanged in size.
  This is a separate diagnostic, not a conversion of the [Flight and
  Duet](flight.md) instruction bytes.
* The [compiled app test](../../tests/signal_rv32.py) checks four
  submissions, six early refusals, all 53 cursor stops (including the
  flush) and 110 rejected captures. This is an emulated entry with
  modeled register reads, **not** an observed hardware submission.
* The [separate SDK test](../../tests/signal_slot.py) checks the
  65,648-byte frame and the original build with the pinned RV32 verifier.
  It does not execute either app. The modeled replacement spans 17
  sectors, 69,632 bytes at `[0x10000, 0x21000)`. Preserve the **3,984**
  bytes after the frame. Restore all 17 original sectors, not just the
  new frame. Full synthetic readback matched. See [why](sector-seam.md).

## Future operator decision, not a flashing procedure

Do not deploy on the strength of this report. Separately approve a brief
app outage and recovery plan with the operator at the board. Confirm
the USB target, manual escape, security state, live slot and boundaries,
fresh double-read reference and matching application/loader/table.
Require a prepared reader and a checked restore source before any write.
Compare the **entire** device before allowing a trial boot and after
restoration. No bootloader, partition, configuration, OTA, eFuse or
pairing changes, chip erase or enlarged write scope. On a mismatch
do not boot the unverified image. On a missed record, reset, or abnormal
behavior, do not keep trying; return to ROM for the approved recovery.
Restore even if the observation succeeds, then verify the original
pairing reconnects. [The LED gate](boot-review.md) remains closed.
