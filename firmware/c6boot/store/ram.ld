/* Offline RAM NOR only. This maps code and reserves stack; no startup code. */
OUTPUT_ARCH(riscv)
ENTRY(_start)
SECTIONS {
    . = 0x100000;
    .text : { *(.text.start) *(.text .text.* .flash.text .flash.text.*) }
    .stack 0x102000 (NOLOAD) : {
        KEEP(*(.stack))
        __stack_top = .;
    }
    ASSERT(ADDR(.text) + SIZEOF(.text) <= ADDR(.stack), "code overlaps stack")
    ASSERT(SIZEOF(.stack) == 48K && __stack_top == 0x10e000, "stack layout mismatch")
    done = park;
}
