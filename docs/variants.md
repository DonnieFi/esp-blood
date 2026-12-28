# Three ways to use Blood on the ESP32-C6

**Want a working Wi-Fi device? Start with [native10][node]. Want to read the first instructions after ROM? Start with [Flight + Duet](firstlight/physical-pair.md).** They answer different questions. No tested image combines both results.

## How much is Blood?

| Build | Implementation files in the node app | Blood-named function bytes / executable bytes |
| --- | ---: | ---: |
| native10 | 23 / 23 | 322,274 / 694,468 · **46.4%** |
| native16 | 26 / 26 | 326,440 / 698,568 · **46.7%** |

Both apps are written entirely in Blood. The right column counts functions whose names begin with `blood$` in the linked application, including the vendor libraries in the denominator. The separate bootloader and ROM are excluded. Optimization can mix languages inside a function, so this is not a language breakdown.

**Flight + Duet uses a different measure.** We traced all 25,682 core instruction bytes to Blood source, plus 2,056 bytes of test-only reporting code in the [hardware run](firstlight/physical-pair.md). That excludes ROM, alignment and data. These are not three points on one scale.

## 1. native10 — a connected device

A real Blue Eyes C6 joined Wi-Fi, acquired a DHCP lease, opened TCP to a configured LAN address, upgraded to WebSocket and signed an OpenClaw challenge. The [hardware report][report] records 25 replies to 25 requests, four completed light shows and 22 programmed LED frames. One command starts the entire sequence; the board times the steps. The BOOT button can start it locally.

[@nskier’s echo server][echo] already has real Wi-Fi and a Blood TCP/IP stack. It waits on port 7 and echoes incoming bytes. Our [client extension][dial] initiates a connection instead. The [node][session] maintains a signed session, handles commands and reconnects with saved credentials. No stock C OpenClaw node, FreeRTOS or lwIP is involved.

The boot ROM and the ESP-IDF second-stage bootloader are **different**. The latter lives in flash. The app links [assembly startup and C services][runtime] as well as Espressif libraries. Allowing vendor Wi-Fi alone would not account for all the non-Blood code.

**Start here:** [Build native10 without flashing][build] · [Inspect the physical reconnect][reconnect].

## 2. native16 — move the runtime into Blood

The [clock decoder][clock] reads the CPU clock setting for the LED driver. The [A/B settings store](../runtime/store/) chooses between two slots, checks CRCs and commits changes. [native16][candidate] integrates these with the signed node. The media adapter operates on RAM snapshots, not physical flash. C services, assembly and the vendor libraries are still linked. **Never flash native16.**

The target for this variant is a Blood runtime with an explicit exception for Espressif Wi-Fi. This still requires real storage, startup, task switching, interrupt and timer handling, and a working interface to the radio. The [clock and interrupt](../runtime/clock-rv32/README.md) and [queue and watchdog](../runtime/service-rv32/README.md) tests are separate programs, not parts of a verified node image.

### How close is this to bare-metal Rust?

The [esp-rs DHCP example][rust] is `no_std`. It runs esp-rtos and Embassy, joins an access point, gets a lease and uses DNS and HTTP to fetch a URL. Its [C6 dependency][sys] links [Espressif archives][blobs]. Bare metal does not mean ROM is the only external code.

native10 already demonstrates the hardware pattern: Wi-Fi, DHCP and an outbound TCP client. It uses the [same C6 radio package version][build] with a different runtime. Its workload is a persistent WebSocket to a configured **same-subnet IPv4 address**, not a DNS lookup or an Internet HTTP test. The client signs its login; the connection is not encrypted. Use an isolated, trusted LAN.

## 3. Flight + Duet — firmware in Blood

In the [source-accounted builds](firstlight/c6-roots.md), Blood selects the stack and trap vector before the application runs. [Flight](firstlight/flight.md) validates, copies and starts a fixed two-section payload. [Duet](firstlight/duet.md) supplies both ends of a seven-frame DHCP, ARP and UDP exchange over shared SRAM. This is a loader and a self-test, not a general bootloader or a Wi-Fi station.

The [ledger](firstlight/c6-roots.md#what-changed) covers the two programs after ROM, not the compiler, ROM or any installed node. The pair needs the custom C6 target pass and LLVM. [Reproduce the source check](firstlight/c6-roots.md#reproduce) with the pinned inputs. Earlier assembly controls remain for comparison.

## What happened on the board?

**28 December 2026 · [FD2 succeeded](firstlight/physical-pair.md).** The ROM loaded 28,028 bytes into SRAM. Flight checked the payload and started Duet. Over USB, the chip returned 14 bytes of ROM acknowledgement plus 196 bytes from Blood, including both complete PING and PONG frames. After RESET, native10 came back on Wi-Fi. Its connection is not Duet’s.

**Earlier attempt.** The ROM acknowledged a different 27,096-byte build, but no application PONG arrived within three seconds. Where it stopped is unknown. Neither trial wrote flash.

RAM describes **where code is loaded**. It does not prevent radio use. This payload had no radio driver. To try a simpler no-Wi-Fi program with the existing bootloader, see the [standalone USB preflight](../README.md#what-runs-on-the-board).

**What would prove the combined goal?** Identify the exact image and its linked inputs, observe a physical startup through the Blood path, then get a fresh response through the C6 radio from an independent network peer. Report any second-stage loader separately. A ROM acknowledgement, an SRAM exchange or another image reconnecting cannot substitute for that result.

[Back to the experiment index](../README.md#what-ran-where)

[node]: https://github.com/DonnieFi/openclaw-esp-blood
[report]: https://github.com/DonnieFi/openclaw-esp-blood/blob/b4473b22fbc94a39c01d05f992856fddc39d6d94/blood-node/docs/hardware10.md
[build]: https://github.com/DonnieFi/openclaw-esp-blood/blob/b4473b22fbc94a39c01d05f992856fddc39d6d94/BUILD.md
[reconnect]: https://github.com/DonnieFi/openclaw-esp-blood/blob/b4473b22fbc94a39c01d05f992856fddc39d6d94/blood-node/docs/wifi-reconnect.md
[dial]: https://github.com/DonnieFi/openclaw-esp-blood/blob/b4473b22fbc94a39c01d05f992856fddc39d6d94/blood-node/net/overlay/stack.blood#L83
[session]: https://github.com/DonnieFi/openclaw-esp-blood/blob/b4473b22fbc94a39c01d05f992856fddc39d6d94/blood-node/app/gateway.blood
[clock]: https://github.com/DonnieFi/openclaw-esp-blood/tree/b4473b22fbc94a39c01d05f992856fddc39d6d94/candidates/native15
[candidate]: https://github.com/DonnieFi/openclaw-esp-blood/tree/b4473b22fbc94a39c01d05f992856fddc39d6d94/candidates/native16
[echo]: https://github.com/nskier/blood-esp/blob/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/examples/wifi_echo/main.blood#L95-L119
[runtime]: https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/compiler/wifi_rt
[rust]: https://github.com/esp-rs/esp-hal/blob/019c337b5029f5a31f8ca3ef5a7ab8538780f595/examples/wifi/embassy_dhcp/src/main.rs#L198-L325
[sys]: https://github.com/esp-rs/esp-hal/blob/019c337b5029f5a31f8ca3ef5a7ab8538780f595/esp-radio/Cargo.toml#L95
[blobs]: https://github.com/esp-rs/esp-wifi-sys/blob/5bd8857ccc0e385629aaff0e60d447a594ecfa0c/esp-wifi-sys-esp32c6/build.rs#L10-L35
