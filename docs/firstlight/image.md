# First Light · an offline C6 application image

**No hardware trial.** This experiment frames the [timer ELF](timer.md),
not the original timed reference. The code runs from SRAM. Neither the
bootloader nor any device data is bundled. No image is retained.

## Independent checks

Use the [standalone tools](standalone.md#reproduce) with esptool **5.7.0**
available in the same Python interpreter as pyelftools and Unicorn. Start
with a fresh output directory, or reuse the verified timer build.

```sh
python3 tooling/build-standalone.py "$BE" --timer-boot --name standalone-timer
elf=.local/standalone-timer/standalone.elf
python3 tests/app_frame.py "$elf"
```

[The framer](../../tooling/firstlight_image.py) checks the two ELF loads
and uses esptool in memory. [The receiver](../../tests/app_frame.py)
independently parses bytes with Python's standard library, compares the
payload against the separately read ELF text, rejects **36** damaged images
and **10** incompatible ELF inputs, and runs the extracted instructions
in RV32. The early fault trial has **no mapped stack**. The later trial
starts with a dirty stack and checks three LED frames including a button
press and release. This step alone does not execute the SDK loader. See the
[verified-load test](sdk-load.md) for the compiled loader check.

| Value | Timer fixture |
|---|---|
| ELF SHA-256 | `b1ba5c8a6cf5ef519cfb245da2e703905dc27990f8d54344565aa662e6d34026` |
| Unsigned app | 65,648 bytes; SHA-256 `08c6028a320923ef46340c509f0c23a11826d81aac51423b4ca2d4ddf57286ae` |
| Profile | ESP32-C6 (13), 4 MiB DIO / 80 MHz, full chip and block revision bounds 0–99, 64 KiB pages |
| Header | `e9 04 02 20`, entry `0x40800000`, appended SHA-256, no signature |
| Descriptor | `firstlight`, version `offline`, Blood tool version in SDK field, no synthetic build date |

| Payload offset | Destination | Bytes | Role |
|---|---|---:|---|
| `0x20` | `0x42000020` | 256 | Mapped app descriptor with input ELF digest |
| `0x128` | `0x40800000` | 2,832 | 2,830 executable bytes including alignment + two zero fill bytes |
| `0xc40` | 0 | 62,424 | Alignment; not loaded into SRAM |
| `0x10020` | `0x42010020` | 32 | Non-executed, mapped SHA-256 of unpadded RX |

The C6 uses [shared instruction and data virtual addresses](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/include/soc/soc_caps.h#L299-L303).
The [v5.5.7 loader](https://github.com/espressif/esp-idf/blob/v5.5.7/components/bootloader_support/src/bootloader_utility.c#L801-L850)
expects **exactly two** mapped segments. Their payload offsets must agree
with their virtual addresses modulo the MMU page size. At the reference
factory start of `0x10000` they occupy different physical pages. The
16 KiB stack is not serialized. Image checksum (XOR `0x0c`) and digest
check accidental damage, not authenticity.

## Additional checks with the original SDK build

Optional: the private [saved build](loader-reference.md) and a clean
[REA checkout](https://github.com/morluto/rea/tree/322824cfdf4614285091d56943686a63168a056d)
at `322824cfdf4614285091d56943686a63168a056d` with its dependencies
and Node 24.24.0 are needed. Do not use a device dump.

```sh
python3 tests/inspect_framing.py "$elf" "$IDF_BUILD" "$REA"
```

[This check](../../tests/inspect_framing.py) pins the loader and partition
table by content, checks the SDK's reported version, runs esptool image
inspection, then asks REA to locate and hash the entire factory slot in
a disposable synthetic 4 MiB file. Configuration and other data partitions
stay erased in the model. The source links explain the layout; they are
not a source-to-binary attestation for the SDK build. No security settings,
remaining watchdog time, permanent mapping, cold start or real electrical
state have been established. The [operator recovery gate](boot-review.md#recovery-gate--plan-only)
still applies.
