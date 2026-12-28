# Simulator only: no boot, peripherals or interrupt setup.
.section .text.start,"ax",@progbits
.global _start
_start:
    la sp, __stack_top
    call esp_app_main
done:
    j done

# LLVM lowers the fixture's array copies to memcpy(dst, src, count).
.global memcpy
memcpy:
    li t0, 336
    bgtu a2, t0, fault
    mv t0, a0
    beqz a2, 2f
1:
    lbu t1, 0(a1)
    sb t1, 0(t0)
    addi a1, a1, 1
    addi t0, t0, 1
    addi a2, a2, -1
    bnez a2, 1b
2:
    ret

.global __blood_trap_assertion_failed_id
.global __blood_trap_bounds_check_id
.global __blood_trap_integer_overflow_id
__blood_trap_assertion_failed_id:
__blood_trap_bounds_check_id:
__blood_trap_integer_overflow_id:
fault:
    ebreak
