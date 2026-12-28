"""Blood-only program inputs for the synchronous frame port and RAM-NOR fixture."""
import re
from shutil import copyfile, copytree
from subprocess import check_output

import build_air as port
import build_airnet as lab
import build_lease as lease
import build_wake as wake
from build_air import REV, ROOT, check, digest, net
from c6failure_abi import REASONS, STORE, expose

PINS = {"wake": ROOT / "docs/firstlight/wake.json", "store": ROOT / "runtime/store-rv32/ledger.json"}
HOOKS = ["__blood_trap_"+reason+"_id" for reason in STORE]


def wake_app(rt, upstream, out, pin):
    check(pin["blood-esp"] == REV and pin["retarget_sha256"] == port.base["RETARGET_SHA"], "Wake compiler pin")
    notice = check_output(["git", "--no-replace-objects", "show", REV+":LICENSE"], cwd=upstream)
    check(notice == (lease.POLICY / "LICENSE.blood-esp").read_bytes(), "upstream notice")
    pins = lab.stage(upstream, out)
    lease.overlay(out / "ws/blood_net", pins, pin)
    check({**port.PINS, **pins} == pin["upstream"], "Wake upstream byte pin")
    wake.publish(out / "ws/ether/main.blood")
    roots = {"esp_app_main": lab.application(rt, out)}
    moves = copytree(net["MOVES"], out / "moves-src")
    loops, = net["lower"](rt, moves, "moves.main", out / "moves-ir")
    (out / "moves.ll").write_text(net["memory"](loops, roots))
    air = copytree(port.AIR, out / "air-src")
    ir, = net["lower"](rt, air, "air.main", out / "air-ir")
    (out / "air.ll").write_text(port.expose(ir, roots))
    for name in ("ether.ll", "moves.ll", "globals.ll", "air.ll", *(f"part-{i}.ll" for i in range(4))):
        check(digest(out / name) == pin["sha256"][name], "Wake application IR: " + name)
    check(all(roots[k] == pin["roots"][k] for k in roots), "Wake application roots")
    (out / "ram.ld").write_text(net["adapt"](port.base["ABI"] / "ram.ld",
        ("LENGTH = 64K", "LENGTH = 216K"), ("ram) + 48K,", "ram) + 64K,"),
        ("ram) + 48K (NOLOAD)", "ram) + 64K (NOLOAD)"),
        (".rodata : ALIGN(4)", ".rodata ORIGIN(ram) + 48K :"),
        ('== 16K, "incorrect stack size")', ('== 128K, "incorrect stack size")\n'
         '    .port ORIGIN(ram) + 192K (NOLOAD) : { . += 24K; } > ram'))))
    check(digest(out / "ram.ld") == pin["sha256"]["ram.ld"], "Wake layout pin")


def network_abi(ir):
    net["abi"](ir)
    for _, name, result, types in port.ABI:
        args, = re.findall(r"^define .*?\b" + result + " @" + name + r"\(([^)]*)\)", ir, re.MULTILINE)
        check([part.split()[0] for part in args.split(",") if part] ==
              ["ptr" if kind == "p" else "i32" for kind in types], "wrong ABI " + name)


def bind_copy(ir):
    pattern = (r'(?m)^define internal fastcc noundef i32 @blood\$moves_moves\.copy\$[0-9a-f]{32}'
               r'\(i32 noundef %arg_0, i32 noundef %arg_1, i32 noundef %arg_2\) [^{}\n]*\{\nentry_alloca:\n')
    start, = re.finditer(pattern, ir)
    end = ir.index('\n}', start.end())
    body = ir[start.end():end]
    body, n = re.subn(r'(?m)^  ret i32 (%\w+)$',
                      r'  %out_ptr = inttoptr i32 \1 to ptr\n  ret ptr %out_ptr', body)
    check(n == 1, 'unexpected copy ABI return')
    signature = ('define dso_local ptr @memcpy(ptr %dst, ptr %src, i32 %arg_2) noinline minsize nounwind '
                 'section ".flash.text" align 2 {\nentry_alloca:\n'
                 '  %arg_0 = ptrtoint ptr %dst to i32\n  %arg_1 = ptrtoint ptr %src to i32\n')
    # Drop the frontend-only reachability root, which calls the old fastcc name.
    bound, n = re.subn(r'(?ms)^define hidden fastcc noundef i8 @blood\$moves_moves\.main\$[0-9a-f]{32}\(\).*?^\}',
                      '', ir[:start.start()] + signature + body + ir[end:])
    check(n == 1 and 'blood$moves_moves.' not in bound, 'unexpected copy root')
    return bound


def store_app(rt, out, front, boot):
    # The store policy and both RAM slot implementations are unchanged.
    front.MACHINE = out / "app"
    front.MACHINE.mkdir()
    for name, dest in [("store/package.blood", "package.blood"), ("store/store.blood", "store.blood"),
                       ("store/store_tests.blood", "nor.blood"), ("store-rv32/main.blood", "main.blood")]:
        copyfile(ROOT / "runtime" / name, front.MACHINE / dest)
    front.compile_root(rt, out, "abstore.main", "esp_app_main", ".flash.text", 2)
    moves = copytree(boot / "copy", out / "moves")
    copyfile(ROOT / "runtime/moves/package.blood", moves / "package.blood")
    raw, = net["lower"](rt, moves, "moves.main", out / "moves-ir")
    (out / "copy.ll").write_text(raw)
    (out / "moves.ll").write_text(bind_copy(raw))
    copyfile(boot / "store/ram.ld", out / "ram.ld")


def failures(rt, out, boot, profile):
    raw, = net["lower"](rt, boot / "failures", "c6failure.main", out / "failures-ir")
    (out / "assertions.ll").write_text(raw)
    (out / "failures.ll").write_text(expose(raw, STORE if profile == "store" else REASONS))
