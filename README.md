![esp-blood: twelve USB heartbeats from an ESP32-C6](assets/banner.svg)

# esp-blood

**[Runtime independence: what still isn't Blood](runtime/feasibility.md)** · Clock, traps, storage, task handoff and radio-frame experiments are offline and separate from the tested firmware.

**Research branch: [First Light](docs/firstlight/README.md)** runs button-to-eyes logic in a separate RV32 simulator executable. It has no linked C runtime, but still uses assembly and generated entry code. **It is not a flash image.** The original hardware-tested USB preflight below uses the upstream C runtime.

**Can this 4 MiB board boot a Blood application?** This small example answers that question before you add Wi-Fi or an OpenClaw Gateway. On a [Reil Industrial Blue Eyes](https://www.reilindustrial.com/products/esp32-c6-blue-eyes) ESP32-C6FH4 it produced all twelve markers in order, then stopped.

Looking for the networked application and the two-pixel light show? See **[openclaw-esp-blood](https://github.com/DonnieFi/openclaw-esp-blood)**.

## What runs

[The application](firmware/preflight/main.blood) waits 250 ms, checks the runtime’s CPU clock report and writes a short line to the C6’s built-in USB Serial/JTAG peripheral if there is buffer space. It repeats this twelve times. No application GPIO writes, Wi-Fi, pairing or LED commands.

The entry point and heartbeat loop are Blood. The existing bootloader stays on the board. The [upstream runtime](https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/compiler/rt) provides assembly startup, C services, memory layout and hardware access. **This is a board example, not a compiler fork or an all-Blood binary.**

### How this differs from nskier’s example

[Upstream blinky](https://github.com/nskier/blood-esp/blob/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/examples/blinky/main.blood) prints UART diagnostics and measures checksum and GPIO register operations. This example uses the same upstream compiler pipeline and runtime, but sends a short, countable sequence over native USB Serial/JTAG. The 4 MiB repack and offline capture checker are specific to this project. It does not change the runtime or add a network stack.

## Build without flashing

Tested on Linux x86-64 with [Blood 0.0.25](https://github.com/anomalyco/blood/releases/tag/v0.0.25), Clang/LLVM/LLD 19.1.7 with the RISC-V backend, Python 3.13 and esptool 5.7.0. Put the tools on `PATH`. Set `BE` to the absolute path of a clean [nskier/blood-esp checkout](https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06) at `39098ca5f6d9c5b92ae1b49b77b263cda110ee06`. The builder checks this revision.

```sh
bash tooling/build-preflight.sh "$BE"
(cd .local/preflight && sha256sum -c SHA256SUMS)
python3 tests/preflight_evidence.py
```

The [build script](tooling/build-preflight.sh) checks the toolchain, repacks the ELF for **4 MiB, DIO, 80 MHz** and checks the app against the [bench digest](firmware/preflight/SHA256SUMS). The app is `.local/preflight/bluecheck-4m.bin`. The other BIN in the upstream output directory uses a 16 MiB header. **Do not flash it to this board.** The script does not open the serial port or write flash.

This is an application, not a complete flash dump. Before installation verify the device, flash size, bootloader, partition table, app offset and rollback copy. Our board used a 1,536,000-byte factory slot at `0x10000`; other boards may differ. Avoid a full-chip erase.

## Inspect the linked application

[symbols.txt](symbols.txt) is the complete output of LLVM 19.1.7 `llvm-nm` on the tested application ELF. Look for `blood$bluecheck_bluecheck.main` and `blood$bluecheck_bluecheck.report` alongside the upstream `_start`, `esp_app_main` and `esp_delay_us`. The separate second-stage bootloader is not part of this ELF.

After building, check the snapshot without overwriting it:

```sh
llvm-nm .local/preflight/upstream/bluecheck.elf | cmp - symbols.txt
```

| Artifact | SHA-256 |
|---|---|
| `bluecheck.elf` | `78d5f2acc121b7101c8198fb69327e1419dea771f72e2c8fd7144c1791492811` |
| `symbols.txt` | `1bc377e1335ce96ea63d677c75154df907f0512d14e7a672250f5dd8c75d6310` |

## Read the result

Capture a single boot over USB Serial/JTAG without timestamps. Some monitors reset the board when opening the port. Look for this pair six times:

```text
BLUECHECK BLOOD C6 160 A
BLUECHECK BLOOD C6 160 B
```

```sh
python3 tooling/check-heartbeats.py < capture.txt
```

The checker allows boot banners before the first marker. It rejects recognizable reset banners after the sequence starts, as well as missing, extra, out-of-order or unexpected markers. Use an uninterrupted capture: resets that emit no banner cannot be detected this way. `BLUECHECK CLOCK OTHER` means the runtime did not report 160 MHz. A short capture is inconclusive: the firmware skips a report if the endpoint is full. A and B are USB text, not pin levels.

| One physical run · 27 Dec 2026 | Result |
|---|---:|
| Application image | 65,936 bytes |
| Markers | 12/12 |
| Median steady interval, first buffered interval excluded | 249.998 ms |

The packed app rebuilt byte for byte from this source. SHA-256: `ec31b13346a1b67bf6be61411850f9b4eda3c6a207c1e6650158d37577ef275e`. This preflight does not measure OpenClaw performance.

Optional host property tests: use Node.js 24+ with `@anomaly/tear` 0.4.0 installed globally, then run `TEAR_ROOT="$(npm root -g)/@anomaly/tear" node --test tests/*.tear.test.mjs`.

## Credits and licence

Original work: [MIT](LICENSE). [blood-esp](https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06) supplies the C6 toolchain and runtime under its own [MIT licence](https://github.com/nskier/blood-esp/blob/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/LICENSE). This repository does not distribute firmware images or private captures.
