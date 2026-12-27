# Machine-mode SRAM simulation only. Enter with global interrupts masked.
.section .text.start,"ax",@progbits
.global _start
_start:
    la sp, __stack_top
    la t0, trap
    csrw mtvec, t0
    li t0, 0x80
    csrs mie, t0                # add MTIE; preserve unrelated enables
    csrsi mstatus, 8
    call esp_app_main
done:
    j done                      # a0: 0 elapsed, 1 exhausted sample budget

.global cycle_hi, cycle_lo
cycle_hi:
    rdcycleh a0
    ret
cycle_lo:
    rdcycle a0
    ret

# Direct vector. Only t0/t1 are used. Hardware masks interrupts on entry.
.balign 4
trap:
    addi sp, sp, -16
    sw t0, 0(sp)
    sw t1, 4(sp)
    csrr t0, mcause
    li t1, 0x80000007           # machine timer interrupt
    bne t0, t1, unexpected
    li t0, 0x80
    csrc mie, t0                # one-shot; not a timer peripheral acknowledgement
    lw t1, 4(sp)
    lw t0, 0(sp)
    addi sp, sp, 16
    mret

unexpected:
    csrr t1, mepc               # leave cause in t0 and interrupted PC in t1
fault:
    j fault

.section .stack,"aw",@nobits
.balign 16
.space 16384
