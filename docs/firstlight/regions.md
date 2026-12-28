# C6 memory requests · First Light

**The SDK's requested regions cover the supervised trace.** This is not
CSR readback from hardware and does not establish physical permissions.
It also does not make the app's executable SRAM read-only.

[Reproduction](../../tests/sdk_regions.py) uses the [pinned artifacts](sdk-load.md)
and the [supervised ELF](session.md):

```sh
python3 tests/sdk_regions.py "$IDF_BUILD" .local/supervised-session/supervised.elf
```

1. Run the SDK's `esp_cpu_configure_region_protection` at
   `0x4086c0f4` on a simulated C6 path with no debugger. Observe the
   actual address and config operands of 14 standard PMP instructions.
   Check the prior config words returned by CSR-set operations against
   an initially clear model.
2. Unicorn 2.1.4 does not implement C6 PMA CSRs. For each of the
   32 custom assignments require a write with no destination register,
   the exact custom register set, exception 2 and an already advanced
   PC. Record each request once. No PC or instruction patch. Check
   seven locked deny gaps alternating with inactive boundary entries and
   three cleared tail entries. The final shifted boundary is
   `0xfffffffc`, not proof of coverage of the last four bytes.
3. Decode TOR and naturally aligned power-of-two PMP regions and compare
   against the [v5.5.7 C6 bootloader policy](https://github.com/espressif/esp-idf/blob/v5.5.7/components/esp_hw_support/port/esp32c6/cpu_region_protect.c)
   and [CSR definitions](https://github.com/espressif/esp-idf/blob/v5.5.7/components/riscv/include/riscv/csr.h).
   The table uses half-open ranges.

| Region | Start | End | Requested | Locked |
|---|---|---|---|---|
| CPU subsystem | 0x20000000 | 0x30000000 | RWX | Yes |
| Mask ROM | 0x40000000 | 0x40050000 | RX | Yes |
| SRAM | 0x40800000 | 0x40880000 | RWX | No |
| Mapped flash | 0x42000000 | 0x43000000 | RX | No |
| Low-power RAM | 0x50000000 | 0x50004000 | RWX | No |
| Peripherals | 0x60000000 | 0x60100000 | RW | Yes |

The second CPU runs the [post-init factory replay](sdk-session.md)
with independent access checks for the app. Require one whole matching
span with the requested rights **even for unlocked machine-mode regions**.
Precheck the complete RX and stack separately. Observe entry, app and
park, plus each executed block and each hooked RAM or MMIO read/write.
The normal fixture performed 42,735 block, 14,838 read and 6,099 write
checks; these are not unique addresses or timing measurements.

Negative controls reject 24 boundary cases, six changed request copies
and five restricted policies covering fetch, stack, controller and
peripheral accesses. They change only the test model. Both Python modes
matched. The trace does not cover every CPU state, all failure paths,
outstanding DMA, reset or physical enforcement. The [gate](boot-review.md)
remains closed.
