; RV32 single-hart instruction fetch synchronization, not Blood syntax.
target datalayout = "e-m:e-p:32:32-i64:64-n32-S128"
target triple = "riscv32-unknown-none-elf"

define void @stage_sync() alwaysinline nounwind {
  call void asm sideeffect "fence.i", "~{memory}"()
  ret void
}
