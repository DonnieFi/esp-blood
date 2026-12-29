/* RAM download only. One ROM-loadable segment; no startup or flash map. */
OUTPUT_ARCH(xtensa)
MEMORY { iram (rx) : ORIGIN = 0x40100000, LENGTH = 32K }
SECTIONS {
    .text : ALIGN(4) {
        *(.literal)
        code_begin = .;
        *(.text)
        code_end = .;
        . = ALIGN(4);
    } > iram
    /DISCARD/ : { *(.note.GNU-stack) }
}
