; First Light simulator backend, not native Blood language features.
target datalayout = "e-m:e-p:32:32-i64:64-n32-S128"
target triple = "riscv32-unknown-none-elf"

@stack = global [16384 x i8] zeroinitializer, section ".stack", align 16
declare void @llvm.write_register.i32(metadata, i32)
!0 = !{!"sp"}

; Do not inline these two boundaries. The receiver observes each actual access.
define i32 @esp_mmio_read32(i32 %addr) noinline nounwind {
  %p = inttoptr i32 %addr to ptr
  %value = load volatile i32, ptr %p, align 4
  ret i32 %value
}

define void @esp_mmio_write32(i32 %addr, i32 %value) noinline nounwind {
  %p = inttoptr i32 %addr to ptr
  store volatile i32 %value, ptr %p, align 4
  ret void
}

; Machine-only operations. Boundary labels emit no instructions.
define void @rv_mask() alwaysinline nounwind {
  call void asm sideeffect "csrci mstatus, 8", "~{memory}"()
  ret void
}

define void @rv_clear() alwaysinline nounwind {
  call void asm sideeffect "csrw mie, zero", "~{memory}"()
  ret void
}

declare zeroext i8 @trap()
define void @rv_vector() alwaysinline nounwind {
  call void asm sideeffect "csrw mtvec, $0\0A.globl abi_entry\0Aabi_entry:", "r,~{memory}"(ptr @trap)
  ret void
}

define void @rv_stack(i32 %top) alwaysinline nounwind {
  call void @llvm.write_register.i32(metadata !0, i32 %top)
  ret void
}

; A normal compiler call spills ra before the stack exists. The only successor
; here is an empty loop. No register value may be live across this handoff.
define void @rv_enter() alwaysinline nounwind {
  call void asm sideeffect "jal ra, esp_app_main\0A.globl park\0Apark:", "~{memory}"()
  ret void
}

define void @rv_cause() alwaysinline nounwind {
  %cause = call i32 asm sideeffect "csrr $0, mcause", "={t0},~{memory}"()
  ret void
}

define void @rv_pc() alwaysinline nounwind {
  %pc = call i32 asm sideeffect "csrr $0, mepc", "={t1},~{memory}"()
  ret void
}

define void @rv_value() alwaysinline nounwind {
  %value = call i32 asm sideeffect "csrr $0, mtval\0A.globl fault_park\0Afault_park:", "={t2},~{memory}"()
  ret void
}
