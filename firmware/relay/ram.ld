/* Simulated upper SRAM. The separate fixed source starts one page later. */
OUTPUT_ARCH(riscv)
ENTRY(_start)
MEMORY { relay (rwx) : ORIGIN = 0x40820000, LENGTH = 64K }
SECTIONS {
    .text : ALIGN(16) {
        KEEP(*(.text.start))
        *(.text .text.* .flash.text .flash.text.* .iram1.text .iram1.text.*)
    } > relay
    ASSERT(SIZEOF(.text) <= 4096, "relay crosses fixed data page")
    .other : { *(.rodata* .srodata* .flash.rodata* .data* .sdata* .bss* .sbss* COMMON) } > relay
    ASSERT(SIZEOF(.other) == 0, "unexpected relay static data")
    .stack ORIGIN(relay) + 48K (NOLOAD) : {
        KEEP(*(.stack))
        __stack_top = .;
    } > relay
    ASSERT(SIZEOF(.stack) == 16K, "incorrect stack size")
    firstlight_start = ABSOLUTE(0x40800000);
}
