/* Deliberately not an ESP bootloader / flash image layout. */
OUTPUT_ARCH(riscv)
ENTRY(_start)
MEMORY { ram (rwx) : ORIGIN = 0x40800000, LENGTH = 64K }
SECTIONS {
    .text : ALIGN(16) {
        KEEP(*(.text.start))
        *(.text .text.* .flash.text .flash.text.* .iram1.text .iram1.text.*)
    } > ram
    .rodata : ALIGN(4) { *(.rodata* .srodata* .flash.rodata*) } > ram
    .data : { *(.data* .sdata* .bss* .sbss* COMMON) } > ram
    ASSERT(SIZEOF(.data) == 0, "unexpected writable static data")
    ASSERT(. <= ORIGIN(ram) + 48K, "stack reservation violated")
    .stack ORIGIN(ram) + 48K (NOLOAD) : {
        KEEP(*(.stack))
        __stack_top = .;
    } > ram
    ASSERT(SIZEOF(.stack) == 16K, "incorrect stack size")
}
