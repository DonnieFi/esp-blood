# Simulator only. Assumes initialized SRAM and external clocks. No ROM calls.
# No data/BSS initialization needed: ram.ld rejects writable static storage.
.section .text.start,"ax",@progbits
.global _start
.type _start,@function
_start:
    .option push
    .option norelax
    la sp, __stack_top
    .option pop
    call esp_app_main
.size _start, .-_start

.global park
.type park,@function
park:
    j park
.size park, .-park

# RV32 ILP32: address a0, write value a1; return value a0.
# Deliberate, externally observable 32-bit MMIO, not an inlined C helper.
.global esp_mmio_read32
.type esp_mmio_read32,@function
esp_mmio_read32:
    lw a0, 0(a0)
    ret
.size esp_mmio_read32, .-esp_mmio_read32

.global esp_mmio_write32
.type esp_mmio_write32,@function
esp_mmio_write32:
    sw a1, 0(a0)
    ret
.size esp_mmio_write32, .-esp_mmio_write32

# Stack reservation is writable but occupies no bytes in the executable file.
.section .stack,"aw",@nobits
.balign 16
.space 16384
