# Simulator-only machine-mode prefix; abi_entry is the original _start.
.section .text.start,"ax",@progbits
.global _start
.type _start,@function
_start:
    csrci mstatus, 8
    csrw mie, zero
    .option push
    .option norelax
    la t0, trap
    .option pop
    csrw mtvec, t0
    j abi_entry
.size _start, .-_start

# Direct mode. Retain the record in registers only: no stack, stores or return.
.section .text.trap,"ax",@progbits
.balign 256
.global trap
.type trap,@function
trap:
    csrr t0, mcause
    csrr t1, mepc
    csrr t2, mtval
.global fault_park
fault_park:
    j fault_park
.size trap, .-trap
