![Flight + Duet on an ESP32-C6. Two peers exchange PING and PONG through shared SRAM.](assets/flight-duet.svg)

<div align="center">

<a href="docs/firstlight/physical-pair.md"><img src="assets/flight-owl.png" width="246" alt="Flight: a red circuit-board owl with electric-blue eyes and a microchip at its heart"></a>

[![ESP32-C6 · Blood 0.0.25](https://img.shields.io/badge/C6%20Blood-0.0.25-D63437?style=flat&labelColor=22364C)](https://github.com/anomalyco/blood/releases/tag/v0.0.25)
[![ESP8266 · 368-byte flash image](https://img.shields.io/badge/ESP8266-368%20B%20flash%20image-D63437?style=flat&labelColor=22364C)](docs/esp8266/flash.md)
[![ESP32-C6 · hardware tested](https://img.shields.io/badge/ESP32--C6-hardware%20tested-007663?style=flat&labelColor=22364C)](docs/firstlight/physical-pair.md)
[![C6 Flight + Duet · 100% of core instructions traced to Blood](https://img.shields.io/badge/C6%20Flight%20%2B%20Duet-100%25%20Blood%20instructions-BA2D2C?style=flat&labelColor=22364C)](docs/firstlight/c6-roots.md#what-changed)
[![MIT licence](https://img.shields.io/badge/License-MIT-166693?style=flat&labelColor=22364C)](LICENSE)
[![Support Donnie on Ko-fi](https://img.shields.io/badge/Ko--fi-Support-BA3946?style=flat&labelColor=22364C&logo=kofi&logoColor=white)](https://ko-fi.com/donniefi)

</div>

# esp-blood

## ESP8266

**Blood Owl Flight boots from a 368-byte flash image on an ESP8266EX.** We unplugged USB. When we plugged it back in, the [blue LED started blinking again](docs/esp8266/flash.md#usb-power-cycle). No computer had to reload the program.

The [firmware](firmware/lx106/main.blood) prints `BLOOD` on UART0, samples GPIO2 before toggling it about every half second and answers `PING` with `PONG`. On the [longer of two recorded flash boots](docs/esp8266/flash.md#evidence-after-reset), we saw **512 alternating readings, 5/5 replies and no restart in 255.5 seconds**.

The factory ROM loads [340 bytes into instruction RAM](docs/esp8266/payload.md#byte-accounting): 274 bytes of instructions, 64 of literals and 2 of padding. The other 28 bytes frame the flash image. No linked C startup, Arduino, RTOS or Wi-Fi.

We wrote the application and [Xtensa LX106 target pass](tooling/lx106target/main.blood) in Blood. Espressif LLVM and the GNU linker turn that into machine code. We flashed the Blood 0.0.25 build. Two clean 0.0.26 builds matched the [flash readback](docs/esp8266/flash.md) byte for byte.

[Rebuild offline](docs/esp8266/flash.md#rebuild-offline) · [RAM vs. flash](docs/esp8266/README.md#ram-download-or-flash-boot) · [Watch the 29-second animation](https://x.com/Donniebuilds/status/2138009669880947036) · [What we contributed to five projects](docs/esp8266/README.md#what-went-back-upstream)

## ESP32-C6

**Flight brings it to life. Duet makes it talk.** On a real ESP32-C6, the factory ROM started **Flight** in RAM. Our Blood loader checked, copied and started **Duet**. The board returned two complete Ethernet frames over USB, carrying the UDP payloads `PING` and `PONG`.

[Read the hardware result](docs/firstlight/physical-pair.md) · [Trace the instructions](docs/firstlight/c6-roots.md) · [Start with USB only](#what-runs-on-the-board) · [People and tools](#credits-and-licence)

<a name="three-variants"></a>
## Three ways to use Blood on the ESP32-C6

| I want to… | Start here | What ran |
| --- | --- | --- |
| **Build a Wi-Fi device** | [native10 · build guide][build] | A real C6 answered [25/25 requests][hardware] and played four light shows. **46.4%** of linked code in Blood-named functions. |
| **Move more of the runtime into Blood** | [native16 · offline lab][candidate] | Blood reads clock settings and manages two settings slots. **46.7%** by the same measure. Storage is simulated. **Never flash it.** |
| **Start from the chip’s ROM** | [Flight + Duet · hardware proof](docs/firstlight/physical-pair.md) | **100%** of the pair’s instruction bytes traced to Blood. Two peers exchanged packets in RAM, **not over Wi-Fi**. |

**What are we counting?** Both node apps have **100% Blood application source** (23/23 and 26/26 implementation files). Their percentages above measure named functions in executable sections, including vendor code in the total. They are not exact language shares. Flight + Duet uses a [separate source ledger](docs/firstlight/c6-roots.md#what-changed), excluding ROM, data and padding.

These are three experiments, not three releases. **Only native10 used real Wi-Fi. It did not start through Flight.** [Compare the layers and the Rust bare-metal example](docs/variants.md).

## What we added to blood-esp

Thanks to [@nskier’s blood-esp][upstream] for the compiler tools, hardware support, Blood TCP/IP stack and [Wi-Fi echo server][echo]. That server listens for an incoming connection. Our [node][node] calls out, signs in over WebSocket and plays an eight-second light show from one command or a BOOT press.

Here we went in the other direction: **below the app**. Blood sets up the [stack and trap vector](firmware/c6boot/entry/main.blood). [Flight](firmware/flight/main.blood) checks the payload before and after copying it. [Duet](runtime/duet/main.blood) runs two peers on one core: four DHCP messages, one ARP frame and a UDP round trip. Our [custom C6 target pass](tooling/c6target/main.blood) and LLVM compile the pair without a linked C runtime, handwritten assembly or vendor radio libraries.

[build]: https://github.com/DonnieFi/openclaw-esp-blood/blob/759d6476c039c5e82ef6f26460c0868514ed439e/BUILD.md
[hardware]: https://github.com/DonnieFi/openclaw-esp-blood/blob/759d6476c039c5e82ef6f26460c0868514ed439e/blood-node/docs/hardware10.md
[candidate]: https://github.com/DonnieFi/openclaw-esp-blood/tree/759d6476c039c5e82ef6f26460c0868514ed439e/candidates/native16
[upstream]: https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06
[echo]: https://github.com/nskier/blood-esp/blob/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/examples/wifi_echo/main.blood
[node]: https://github.com/DonnieFi/openclaw-esp-blood

## What ran where?

Two separate ESP32-C6 hardware checks are documented here: the [Flight → Duet RAM run](docs/firstlight/physical-pair.md) and the [12-marker USB preflight](#what-runs-on-the-board) under the existing bootloader. The index below also includes offline controls and earlier trials. The build commands on this page target those controls or the preflight, not the instrumented hardware pair.

<details>
<summary>Open the full experiment index, with controls and reproduction steps</summary>

**ROM → Blood loader → Blood app, in simulation:** On one RV32 core, the [original C6 ROM](docs/firstlight/rom.md) loads [our fixed SRAM relay](docs/firstlight/relay.md), which checks 324 words and calls the [passive diagnostic](docs/firstlight/inherited.md). No SDK second stage or linked C runtime on this path. Both jumps are CPU instructions. The diagnostic reports and parks; it does **not** light the LEDs. The loader adds 816 image bytes versus starting the same app directly. [Reproduce it offline](docs/firstlight/relay.md#reproduce-the-full-chain).

**Observable boot report, in simulation:** A [second fixed relay](docs/firstlight/beacon.md) starts a six-byte Blood USB report. It distinguishes a reset flag the ROM banner omits. The two executable spans total 1,564 bytes, with no linked C runtime. A USB write is not a delivery receipt. [Replay the experiment](docs/firstlight/beacon.md#reproduce-the-full-experiment).

**First Light, in simulation:** A single [Blood startup and LED application](docs/firstlight/owned.md) runs on an emulated RV32 core with no linked C runtime, SDK stage or grant mailbox. It produced clear → colour → clear in eight modeled profiles. Of 11,278 executable bytes, [10,966 come from Blood roots](docs/firstlight/direct-owned.json), 52 from inline assembly, 28 from glue and 232 from padding. Those eight sessions assume an initially inactive watchdog. In a [separate replay from ROM reset](docs/firstlight/rom.md#reset-through-the-original-flash-loader-to-blood), Espressif’s original RV32 loader copied the same program and jumped into it. Blood **refused the modeled flashboot default** before any peripheral write. No LEDs ran on that path.

**Not for installation.** The [unchanged SDK path](docs/firstlight/rom.md#one-cpu-from-rom-reset-through-sdk-to-blood) reaches Blood but supplies no time grant, so the app stops before LED setup. Only a [separate experiment](docs/firstlight/boot-review.md#repeat-the-offline-checks) supplies such a grant. [Reproduce the SRAM experiment](docs/firstlight/direct.md#run-both-experiments) · [Replay from ROM reset](docs/firstlight/rom.md#repeat-the-offline-suite) · [Why the board test is on hold](docs/firstlight/boot-review.md).

| Example | Evidence | What it tests |
|---|---|---|
| [USB preflight](firmware/preflight/main.blood) | Physical board | The 65,936-byte application alternates A/B six times using the upstream runtime. |
| [Single SRAM load](docs/firstlight/direct.md) | RV32 simulation | Read-only status, one-segment C6 frame and corruption checks. |
| [Transaction-bound lease candidate](docs/firstlight/lease.md) | Two RV32 CPUs, offline only | Requires an earlier accepted request before binding or renewing. Fixes zero-lease announcements and unsolicited extension in a **separate** image. [Replay both](docs/firstlight/lease.md#reproduce-the-comparison). |
| [Station and server through the frame ABI](docs/firstlight/airnet.md) | Two RV32 CPUs sharing only staged bytes | DHCP and ARP in 14 paired trials with 62 delivered frames. [Replay offline](docs/firstlight/airnet.md#reproduce). No Wi-Fi association or RF. |
| [Duet: network self-test](docs/firstlight/duet.md) | One emulated RV32 CPU from original ROM reset | Both Blood peers, seven frames, DHCP → ARP → UDP. No host-generated packets, radio or sockets. [Reproduce all three builds](docs/firstlight/duet.md#reproduce-all-three-versions). |
| [Flight: two-section loader](docs/firstlight/flight.md) | Original C6 ROM → Blood loader → Duet, simulated | Both jumps made by the guest. Same seven frames as the direct path. No SDK stage, physical boot or radio. |
| [Blood-source C6 builds](docs/firstlight/c6-roots.md) | 17 offline RV32 programs, custom Blood target pass | Blood source now specifies all 25,682 Flight + Duet instruction bytes, including the [previous 106](docs/firstlight/c6.md). Not a whole-node or radio result. |
| [Clock and interrupt return](runtime/clock-rv32/README.md) · [Queue and progress supervisor](runtime/service-rv32/README.md) | Three further offline Blood programs | The CPU executes a machine interrupt return and both services use Blood callbacks. Timers and service inputs are still simulated. |
| [Network from ROM reset](docs/firstlight/wake.md) | Two simulated CPUs, no radio | A fresh turn response stops a retained page from causing a new DHCP request without a producer. 22 peer pairs, 134 delivered frames. [Replay](docs/firstlight/wake.md#reproduce-the-full-experiment). |
| [Frame ownership](docs/firstlight/air.md) | RV32, simulated SRAM | Nine public Wi-Fi-facing signatures, four lab controls, a 12-slot FIFO and explicit TX completion. |
| [Standalone station policy](docs/firstlight/station.md) | RV32, one queued frame per turn | Blood retires the full stack at an unanswered lease deadline. No radio involved. |
| [Standalone Blood networking](docs/firstlight/network.md) | RV32 + memory-only frame queue | A real NetStack with no linked C runtime, sockets or radio. Not an ESP image. |
| [Reset and retained state](docs/firstlight/expiry.md) | Original ROM → unchanged LED app, offline | After an earlier colour command, no replacement frame was requested on the tested reset paths. A refusal does **not** guarantee dark pixels. [Replay](docs/firstlight/expiry.md#reproduce-the-full-experiment). |
| [RAM download and startup](docs/firstlight/ram-usb.md) | Original ROM and virtual USB peer, one RV32 core | All 196 words copied. Blood refuses output on the documented SLC profile, despite successful ROM acknowledgements. [Replay](docs/firstlight/ram-usb.md#reproduce-the-complete-experiment). |
| [One-shot USB report](docs/firstlight/beacon.md) | Original ROM → Blood relay → Blood app, one simulated RV32 core | Two reset flags, 80 reset-origin runs and 16 interruption checks. No physical serial traffic. |
| [Blood SRAM loader](docs/firstlight/relay.md) | One C6 ROM simulation through two Blood programs | Fixed entry, readback, two CRC passes, 1,840 fault refusals in isolated runs. No installable bootloader. |
| [Passive cold-boot report](docs/firstlight/inherited.md) | ROM → Blood, no app peripheral writes | The same POWERON banner hides two reset-flag states. Matching registers do not prove remaining time. |
| [ROM reset to Blood](docs/firstlight/rom.md#reset-through-the-original-flash-loader-to-blood) | One RV32 core, synthetic peripherals | Two programs loaded and safely refused. Six stalled operations stayed in ROM. |
| [Blood-owned startup](docs/firstlight/owned.md) | RV32 simulation | Conditional watchdog activation and LED session, including lost-write and expiry controls. |
| [First Light](docs/firstlight/README.md) | RV32 simulation | A debounced button drives two pixels without linking a C runtime. Assembly and generated code remain. |
| [First Light · standalone](docs/firstlight/standalone.md) | RV32 simulation | Blood reset, button application and trap path. No C runtime or entry wrapper. Seven inline machine instructions remain. |
| [GPIO9 takeover](docs/firstlight/takeover.md) | RV32 simulation | An optional Blood startup path changes one routing bit only under explicit assumptions. Refuses unsafe handoffs and checks readback before LED setup. |
| [SYSTIMER preflight](docs/firstlight/timer.md) | RV32 simulation | Qualifies three 52-bit observations before the GPIO9 takeover. Rejects stale snapshots, conflicting gates and hidden rollovers. |
| [App framing](docs/firstlight/image.md) | Offline image inspection + RV32 | Two flash mappings, exact SRAM payload, checksum and digest; the extracted code drives three simulated frames. Not a boot test. |
| [SDK verified load](docs/firstlight/sdk-load.md) | Original SDK RV32 code + modeled ROM | Checks and copies the framed program, rejects ten damaged inputs. This is not a replacement bootloader. |
| [Factory to First Light](docs/firstlight/sdk-handoff.md) | Continuous RV32 simulation | The SDK selects the factory partition, checks the image and jumps into Blood. Scripted press and release yield off → on → off. Starts **after** SDK initialization. |
| [Supervised entry](docs/firstlight/supervised.md) | RV32 simulation | Requires a direct trap-vector readback before stack use and two quiet interrupt snapshots. No hardware interrupt dispatch is claimed. |
| [RTC age witness](docs/firstlight/witness.md) | 20 ROM → SDK → Blood simulations | Estimates a conditional bound at capture only. Identical observations can hide an unsafe margin. No mailbox, watchdog service or pin writes. |
| [Signal: observable startup](docs/firstlight/signal.md) | Physical app-only trial and restore | Manual ROM entry verified. One temporary 17-sector write and restore; all 4 MiB matched the original. The USB listener received zero bytes, so diagnostic execution is unconfirmed. |
| [Recovery boundary](docs/firstlight/sector-seam.md) | In-memory cuts and compiled SDK verification | The SDK accepted the diagnostic with 3,984 neighboring bytes missing. Restoration requires full readback, not just a valid app. |
| [Two-clock startup](docs/firstlight/dual-clock.md) | RV32 simulation | Blood qualifies SYSTIMER against the LP counter, including both wrap boundaries. Not frequency calibration. |
| [Watchdog budget](docs/firstlight/watchdog.md) | SDK call trace + Blood RV32 simulation | Checks progress and two clocks before requesting RTC service. The SDK timeout is **not** proof of time left at entry. |
| [Pin ownership](docs/firstlight/ownership.md) | SDK headers + Blood RV32 simulation | Checks both pins, output aliases, 94 input selectors and all RMT channels before a simulated handoff. Leaves both outputs disabled. |
| [XTAL transmitter](docs/firstlight/transmitter.md) | RV32 simulation | Read back two RMT blocks and decoded off → on → off. The strict control refuses 25/40 valid simulated schedules. |
| [Paced TX](docs/firstlight/pacing.md) | Responsive RV32 simulation | Same 40 schedules: 40/40 accepted after a late busy observation. Wrong-divider controls refused. No physical waveform measurement. |
| [Finite First Light session](docs/firstlight/session.md) | Integrated RV32 simulation | Off → qualified BOOT press → on → release → off. Three simulated RTC service requests. The test-only time grant is not supplied by a real loader. |
| [SDK to supervised session](docs/firstlight/sdk-session.md) | Single post-init RV32 run | Factory selection and verification through the SDK’s own jump and three simulated frames. With no artificial time grant the app refuses before pin takeover. |
| [ROM → SDK → Blood](docs/firstlight/rom.md#one-cpu-from-rom-reset-through-sdk-to-blood) | Continuous RV32 simulation | The original loader reaches the application. Without a time grant it refuses before LED setup. |
| [SDK CPU entry](docs/firstlight/sdk-entry.md) | One RV32 run from second-stage entry | Checks actual early initialization and the jump into Blood. PLL and SPI stalls outlast the test limit; ordinary input supplies no time grant. |
| [Executable bytes](docs/firstlight/elf-ledger.md) | 12 reproduced app ELFs | Supervised session: 9,870 Blood-root output + 28 glue + 52 assembly + 48 alignment. No C runtime in these app ELFs. |
| [CPU regions](docs/firstlight/regions.md) | SDK requests + RV32 access checks | App execution, stack and MMIO fit the requested profile. SRAM is requested RWX, not enforced RX. |
| [Checked SRAM copy](runtime/stagecopy/README.md) | RV32 simulation | Blood copies the reviewed First Light code and checks every word. The simulator handles the jump. No bootloader replacement. |
| [CPU handoff](runtime/stagejump/README.md) | RV32 simulation | After readback, the CPU jumps to First Light without a host PC change. The simulator still supplies a trusted source and controls execute permissions. |
| [RMT clock check](runtime/rmtclock/README.md) | RV32 simulation | A read-only Blood probe distinguishes two ESP-IDF divider settings. First Light matches the legacy setting. Physical timing remains unmeasured. |
| [Progress supervisor](runtime/health/README.md) | Blood host tests and RV32 simulation | Both scheduler and worker must advance before a service decision. A fault or expired deadline blocks service until reinitialization. No hardware watchdog is fed. |
| [USB diagnostic](runtime/usb/README.md) | RV32 simulation | Sends `ALIVE\n` one byte at a time. If the FIFO fills, the next call resumes the line. Submission is not proof the host received it. |
| [Interrupted storage](runtime/store-rv32/README.md) | RV32 simulation | Tests both slot orders at every erase and program prefix for a 336-byte replacement. No device data. |

The [runtime inventory](runtime/feasibility.md) covers clocks, traps, task handoff and radio frames. **The offline fixtures are not installation candidates.** The [loader check](docs/firstlight/loader-reference.md) found no overlap with First Light’s SRAM ranges. It cannot tell us how much watchdog time remains at entry. See the [boot review](docs/firstlight/boot-review.md) before considering hardware work.

</details>

## What runs on the board

![esp-blood: twelve USB heartbeats from an ESP32-C6](assets/banner.svg)

**USB preflight:** A 4 MiB [Reil Industrial Blue Eyes](https://www.reilindustrial.com/products/esp32-c6-blue-eyes) ESP32-C6FH4 sent **12/12 markers in order** over built-in USB Serial/JTAG. No Wi-Fi, Gateway or external USB-to-UART adapter is needed.

[Build the preflight](#build-without-flashing) · [Check a capture](#read-the-result) · [Inspect linked symbols](#inspect-the-linked-application) · [OpenClaw node and LED demo](https://github.com/DonnieFi/openclaw-esp-blood)

[The application](firmware/preflight/main.blood) waits 250 ms, checks the runtime’s CPU clock report and writes a short line to the C6’s built-in USB Serial/JTAG peripheral if there is buffer space. It repeats this twelve times. No application GPIO writes, Wi-Fi, pairing or LED commands.

The entry point and heartbeat loop are Blood. The existing bootloader stays on the board. The [upstream runtime](https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/compiler/rt) provides assembly startup, C services, memory layout and hardware access. **This is not the Flight + Duet startup path.**

### How this differs from nskier’s example

[Upstream blinky](https://github.com/nskier/blood-esp/blob/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/examples/blinky/main.blood) prints UART diagnostics and measures checksum and GPIO register operations. The USB preflight uses the same upstream compiler pipeline and runtime, but sends a short, countable sequence over native USB Serial/JTAG. The 4 MiB repack and offline capture checker are specific to this project. It does not change the runtime or add a network stack.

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

[Separate USB and SDK byte ledgers](docs/firstlight/baseline-ledger.md) distinguish the preflight runtime from the original second stage. Neither is part of the C-runtime-free [First Light application builds](docs/firstlight/elf-ledger.md).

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

Optional property tests: use Node.js 24+ with `@anomaly/tear` 0.4.0 installed globally. The USB-only test needs no emulator:

```sh
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
node --test tests/heartbeat.tear.test.mjs
```

For all 20 properties use the [standalone toolchain and simulator](docs/firstlight/standalone.md#reproduce) and GNU patch (tested with 2.8). Use fresh output names as below. The firmware checks execute compiled RV32 code. The separate [storage replay](runtime/store-rv32/README.md#reproduce-the-prefix-sweep) also runs the exhaustive sweep; if you already ran it with tag `ready`, omit the `store_ledger.py` build below. If the [RTC replay](docs/firstlight/witness.md) already ran with that tag, also omit the witness build.

```sh
python3 tooling/build-standalone.py "$BE" --guard-boot --name standalone-guard
python3 tooling/build-standalone.py "$BE" --timer-boot --name standalone-timer
python3 tooling/build-supervised.py "$BE" --probe clock --name supervised-clock
python3 tooling/build-supervised.py "$BE" --probe pace --name supervised-pace
python3 tooling/build-network.py "$BE"
python3 tooling/build-network.py "$BE" --station
python3 tooling/direct.py inherited gate --build "$BE" --check
python3 tooling/build_relay.py "$BE" gate
python3 tooling/build_air.py "$BE" gate
python3 tooling/build_lease.py "$BE" gate
python3 tooling/direct.py owned gate --build "$BE" --check
python3 tooling/build_beacon.py gate --build "$BE" --check
python3 tooling/build_wake.py "$BE" gate
python3 tooling/build_duet.py "$BE" ready
python3 tooling/build_duet_sized.py "$BE" ready
python3 tooling/build_duet_confirmed.py "$BE" ready
python3 tooling/build_flight.py "$BE" ready
python3 tests/store_ledger.py ready "$BE"
python3 tooling/build_witness.py readya --build "$BE" --check
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
node --test --test-concurrency=1 tests/*.tear.test.mjs
```

## Credits and licence

Thank you to the people who made these experiments possible:

- **[@nskier](https://github.com/nskier)** built [blood-esp][upstream]. Its C6 toolchain and Blood network stack gave Duet its starting point.
- **[Anomaly (@anomalyco)](https://github.com/anomalyco)** and contributors built [Blood](https://github.com/anomalyco/blood), the language and compiler, and [Tear](https://github.com/anomalyco/tear), which we use for property tests.
- **[Vincent Koc (@vincentkoc)](https://github.com/vincentkoc)** created [Blood Anything](https://github.com/vincentkoc/blood-anything). We used it for two small ports in the [companion node project](https://github.com/DonnieFi/openclaw-esp-blood/blob/759d6476c039c5e82ef6f26460c0868514ed439e/README.md#credit-and-licence), not to generate Flight or Duet.
- **[@morluto](https://github.com/morluto)** and the [REA (Reverse Engineer Anything)](https://github.com/morluto/rea) contributors gave us a second way to [check the compiled files](docs/firstlight/c6-roots.md#results-and-limits). REA 7.2.0 identified 17 offline ELFs by hash and architecture. Our source ledger accounts for the instructions.

Original work: [MIT](LICENSE). [blood-esp](https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06) supplies the C6 toolchain and runtime under its own [MIT licence](https://github.com/nskier/blood-esp/blob/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/LICENSE). This repository does not distribute firmware images or private captures.

## Support

If this is useful, you can support it on [Ko-fi](https://ko-fi.com/donniefi).
