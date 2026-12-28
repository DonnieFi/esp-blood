/* Offline only: the two-slot NOR array lives on the simulated stack. */
OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
    . = 0x100000;
    .text : { *(.text.start) *(.text .text.* .flash.text .flash.text.*) }
    .stack ALIGN(4096) (NOLOAD) : {
        . += 48K;
        __stack_top = .;
    }
}
