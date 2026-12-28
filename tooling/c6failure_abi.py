"""Bind three Blood-generated, non-returning leaves to the C6 compiler ABI."""
import re

REASONS = ("bounds_check", "requires_violation", "integer_overflow")
STORE = ("assertion_failed", "bounds_check", "integer_overflow")


def expose(ir, reasons=REASONS):
    # The pinned wasm-to-ILP32 pass ran first; retain only the target directives,
    # intrinsic declaration and the three user function bodies, not exports,
    # llvm.used, the frontend-only main or any hosted code.
    target = [line for line in ir.splitlines() if line.startswith("target ")]
    if target != ['target datalayout = "e-m:e-p:32:32-i64:64-n32-S128"',
                  'target triple = "riscv32-unknown-none-elf"']:
        raise ValueError("unexpected failure target")
    trap, = re.findall(r"(?m)^declare void @llvm\.trap\(\)[^\n]*$", ir)
    out = [*target, trap]
    for reason in reasons:
        pattern = (rf"(?ms)^define internal fastcc i8 @blood\$c6failure_c6failure\.{reason}"
                   r"\$[0-9a-f]{32}\(([^)]+)\) ([^\n{]+)\{\n(.*?)^\}")
        (params, attrs, body), = re.findall(pattern, ir)
        if params != "i32 noundef %arg_0, i32 noundef %arg_1" or "noinline" not in attrs.split():
            raise ValueError("unexpected Blood failure signature: " + reason)
        # Confirm the pinned frontend shape before imposing void/noreturn;
        # copy its whole body untouched.
        expected = (
            "entry_alloca:\n"
            "  %slot_0 = alloca i32, align 4\n"
            "  %slot_1 = alloca i32, align 4\n"
            "  store i32 %arg_0, ptr %slot_0, align 4\n"
            "  store i32 %arg_1, ptr %slot_1, align 4\n"
            "  br label %bb_0\n"
            "bb_0:\n"
            "  call void @llvm.trap()\n"
            "  unreachable\n"
        )
        if body != expected:
            raise ValueError("unexpected Blood fail-stop body: " + reason)
        # Strip frontend-only noundef promises and use the established symbol,
        # C calling convention, void result, and cold/noreturn/noinline policy.
        args = params.replace("noundef ", "")
        out.append(f"define hidden void @__blood_trap_{reason}_id({args}) "
                   "cold noreturn noinline nounwind {\n" + body + "}")
    return "\n".join(out) + "\n"
