target datalayout = "e-m:e-p:32:32-i64:64-n32-S128"
target triple = "riscv32-unknown-none-elf"

; Single inlined word store, not a call or a loop. Blood selects the range.
define void @rv_zero32(i32 %addr) alwaysinline nounwind {
  %p = inttoptr i32 %addr to ptr
  store volatile i32 0, ptr %p, align 4
  ret void
}

define i8 @rv_read8(i32 %addr) noinline nounwind {
  %p = inttoptr i32 %addr to ptr
  %value = load volatile i8, ptr %p, align 1
  ret i8 %value
}
define void @rv_write8(i32 %addr, i8 zeroext %value) noinline nounwind {
  %p = inttoptr i32 %addr to ptr
  store volatile i8 %value, ptr %p, align 1
  ret void
}
declare void @llvm.trap()
define hidden void @__blood_trap_bounds_check_id(i32 %f, i32 %expr) cold noreturn noinline nounwind {
  call void @llvm.trap()
  unreachable
}
define hidden void @__blood_trap_requires_violation_id(i32 %f, i32 %expr) cold noreturn noinline nounwind {
  call void @llvm.trap()
  unreachable
}
define hidden void @__blood_trap_integer_overflow_id(i32 %f, i32 %expr) cold noreturn noinline nounwind {
  call void @llvm.trap()
  unreachable
}
