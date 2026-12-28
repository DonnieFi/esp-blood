; Only operations unavailable in the Blood 0.0.25 frontend.
target datalayout = "e-m:e-p:32:32-i64:64-n32-S128"
target triple = "riscv32-unknown-none-elf"

define void @rv_sync() alwaysinline nounwind {
  call void asm sideeffect "fence.i", "~{memory}"()
  ret void
}

define i32 @rv_status() alwaysinline nounwind {
  %s = call i32 asm sideeffect "csrr $0, mstatus", "=r,~{memory}"()
  ret i32 %s
}

define i32 @rv_mie() alwaysinline nounwind {
  %s = call i32 asm sideeffect "csrr $0, mie", "=r,~{memory}"()
  ret i32 %s
}

define i32 @rv_pending() alwaysinline nounwind {
  %s = call i32 asm sideeffect "csrr $0, mip", "=r,~{memory}"()
  ret i32 %s
}

define i32 @rv_mtvec() alwaysinline nounwind {
  %s = call i32 asm sideeffect "csrr $0, mtvec", "=r,~{memory}"()
  ret i32 %s
}

declare zeroext i8 @trap()
define i32 @rv_trap_address() alwaysinline nounwind {
  ret i32 ptrtoint (ptr @trap to i32)
}
