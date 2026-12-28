"""Build the scripted queue and supervisor from Blood, keeping a real callback ABI."""
import argparse
import importlib.util
import json
import shutil
from io import BytesIO
from pathlib import Path

import build_c6roots as roots
import clock_roots as clock
from build_air import REV, ROOT
from elf_ledger import BASE, Ledger, digest, functions, layout, require, sites
from elftools.elf.elffile import ELFFile

HERE = ROOT / "runtime/service-rv32"
PIN = HERE / "ledger.json"
PROFILES = {"queue": ("radioqueue.main", "mock_radio", 382),
            "health": ("healthprobe.main", "health_next", 522)}
OBJECTS = ("reset.o", "app.o", "exchange.o")


def stage(src, dst):
    dst.mkdir()
    for path in sorted(src.glob("*.blood")):
        shutil.copyfile(path, dst / path.name)


def run(out, *args):
    return clock.run(*args, cwd=out)


def only_imports(out, obj, *symbols):
    require(run(out, "llvm-nm", "-j", "-u", obj).splitlines() == list(symbols), "unexpected imports: "+obj)


def optimize(out, src, dst, exports, pipeline="default<Oz>"):
    require(" asm " not in (out / src).read_text(), "inline assembly: "+src)
    run(out, "opt", "-internalize-public-api-list=" + exports,
        f"-passes=verify,internalize,globaldce,{pipeline},globaldce,verify",
        src, "-S", "-o", dst)


def object_file(out, src, obj):
    run(out, "llc", *clock.FLAGS, "-verify-machineinstrs", "-filetype=obj", src, "-o", obj)


def common(rt, front, out, selector):
    front.MACHINE = out / "reset-src"
    stage(HERE / "reset", front.MACHINE)
    front.compile_root(rt, out, "offlineentry.main", "_start", ".text.start", 2)
    roots.select(selector, "reset", out / "_start.ll", out / "reset.ll")
    optimize(out, "reset.ll", "reset-opt.ll", "_start,stack")
    run(out, "llc", *clock.FLAGS, "-stop-after=finalize-isel", "reset-opt.ll", "-o", "raw.mir")
    roots.select(selector, "early", out / "raw.mir", out / "selected.mir")
    run(out, "llc", *clock.FLAGS, "-start-after=finalize-isel", "-stop-after=branch-relaxation",
        "selected.mir", "-o", "relaxed.mir")
    roots.select(selector, "late", out / "relaxed.mir", out / "direct.mir")
    run(out, "llc", *clock.FLAGS, "-verify-machineinstrs", "-start-after=branch-relaxation",
        "direct.mir", "-filetype=obj", "-o", "reset-selected.o")
    run(out, "llvm-objcopy", "--globalize-symbol=park", "--redefine-sym=park=done",
        "reset-selected.o", "reset.o")
    only_imports(out, "reset.o", "esp_app_main")

    stage(HERE / "exchange", out / "exchange-src")
    ir, = roots.net["lower"](rt, out / "exchange-src", "offlineexchange.main", out / "exchange-ir")
    (out / "exchange-raw.ll").write_text(ir)
    # Bind only the function signature; its body comes unchanged from Blood.
    bound = clock.one(
        r"^define (?:hidden|internal) fastcc noundef i32 "
        r"(@blood\$offlineexchange_offlineexchange\.exchange\$[a-f0-9]{32})"
        r"\(i32 noundef (%[a-zA-Z_0-9]+)\) [^{\n]*\{",
        r'define dso_local i32 \g<1>(i32 noundef \g<2>) minsize noinline nounwind section ".text.exchange" align 2 {',
        ir)
    # Discard the frontend-only caller, leaving the original callback body.
    bound = clock.one(
        r"(?s:^define [^\n]*@blood\$offlineexchange_offlineexchange\.main\$[a-f0-9]{32}\(\) [^\n]*\n.*?^}\n)",
        "", bound)
    bound = clock.one(
        r"@blood\$offlineexchange_offlineexchange\.exchange\$[a-f0-9]{32}", "@exchange", bound)
    (out / "exchange.ll").write_text(bound)
    optimize(out, "exchange.ll", "exchange-opt.ll", "exchange")
    object_file(out, "exchange-opt.ll", "exchange.o")
    only_imports(out, "exchange.o")



def hashes(out, files):
    return {name: digest((out / name).read_bytes()) for name in files}


def inspect(out, profile, callback, size):
    elf = ELFFile(BytesIO((out / (profile+".elf")).read_bytes()))
    require(elf.elfclass == 32 and elf.little_endian and elf["e_machine"] == "EM_RISCV"
            and elf["e_entry"] == BASE, "expected the RV32 reset entry")
    code = elf.get_section_by_name(".text").data()
    loads = [(s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_memsz"], s.data())
             for s in elf.iter_segments(type="PT_LOAD")]
    require(len(code) == size and loads == [(BASE, BASE, 5, size, code),
                                           (BASE+49152, BASE+49152, 6, 16384, b"")], "load regions")
    obj = {k: ELFFile(BytesIO((out / k).read_bytes())) for k in OBJECTS}
    ledger = Ledger(elf, ("blood_reset", "blood_callback"))
    parts = layout((out / (profile+".map")).read_text(), obj, ledger)
    require(parts == {("reset.o", ".text.start"): BASE, ("app.o", ".flash.text"): BASE+10,
                      ("exchange.o", ".text.exchange"): BASE+size-2}, "link order or provenance")
    fn = functions(elf)
    require(fn["_start"][:2] == (BASE, 10) and fn[callback][:2] == (BASE+size-2, 2), "wrong ABI boundary")
    tag = PROFILES[profile][0].split(".")[0]
    require("esp_app_main" in fn and all(n in ("_start", "esp_app_main", callback)
            or n.startswith("blood$"+tag+"_") for n in fn), "unexpected function")
    require(sites(obj, parts, code, elf) == (set(), {BASE+4}), "reset transfer")
    require(code[:4] == (0x40810137).to_bytes(4, "little") and code[8:10] == b"\x01\xa0"
            and code[-2:] == b"\x82\x80", "stack, park or callback")
    for name, (addr, width, _) in fn.items():
        owner = "blood_reset" if name == "_start" else "blood_callback" if name == callback else "blood_root"
        ledger.assign(addr, width, owner)
    return ledger.finish()


def profile_build(rt, front, out, name):
    entry, callback, size = PROFILES[name]
    case = out / name
    case.mkdir()
    front.MACHINE = case / "app-src"
    stage(ROOT / "runtime" / name, front.MACHINE)
    front.compile_root(rt, case, entry, "esp_app_main", ".flash.text", 2)
    # Preserve scalar stores instead of introducing a libc memset. Keep the
    # identity exchange in a separate object so it cannot be optimized away.
    optimize(case, "esp_app_main.ll", "app-opt.ll", "esp_app_main",
             "always-inline,function(sroa,mem2reg,instcombine,simplifycfg)")
    object_file(case, "app-opt.ll", "app.o")
    only_imports(case, "app.o", callback)
    shutil.copyfile(out / "reset.o", case / "reset.o")
    run(case, "llvm-objcopy", "--redefine-sym=exchange="+callback, out / "exchange.o", "exchange.o")
    only_imports(case, "exchange.o")
    trace = run(case, "ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined", "--fatal-warnings",
                "--trace", "-T", clock.ABI, "-Map="+name+".map", *OBJECTS, "-o", name+".elf")
    require(trace.splitlines() == list(OBJECTS), "unexpected link inputs")
    only_imports(case, name+".elf")
    (case / "disassembly.txt").write_text(run(case, "llvm-objdump", "-d", name+".elf")+"\n")
    files = [*OBJECTS, "esp_app_main.ll", "app-opt.ll", name+".map", name+".elf", "disassembly.txt"]
    return {"ledger": inspect(case, name, callback, size), "sha256": hashes(case, files)}


def build(upstream, tag):
    out = ROOT / ".local" / ("service-"+tag)
    require(tag.isascii() and tag.isalnum() and tag == tag.lower()
            and not out.exists() and not out.is_symlink(), "fresh lowercase alphanumeric tag required")
    spec = importlib.util.spec_from_file_location("services_front", ROOT / "tooling/build-standalone.py")
    front = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(front)
    pins = json.loads(clock.PIN.read_bytes())
    require(pins["blood-esp"] == REV and clock.run("blood", "--version") == pins["blood"], "toolchain pin")
    require(all(v in clock.run(k, "--version").splitlines() for k, v in pins["tools"].items()), "LLVM pin")
    rt = roots.base["load_retarget"](upstream)
    out.mkdir(parents=True)
    selector = out / "c6target"
    clock.run("blood", "build", "c6target.main", "--release", "-o", selector, cwd=roots.TARGET)
    common(rt, front, out, selector)
    profiles = {k: profile_build(rt, front, out, k) for k in PROFILES}
    paths = [*HERE.rglob("*.blood"), *roots.TARGET.glob("*.blood"), clock.ABI, clock.PIN,
             ROOT / "tooling/service_roots.py", ROOT / "tooling/build-standalone.py",
             ROOT / "tooling/build_c6roots.py", ROOT / "tooling/clock_roots.py"]
    for name in PROFILES:
        paths.extend((ROOT / "runtime" / name).glob("*.blood"))
    shared = ["_start.ll", "reset.ll", "reset-opt.ll", "raw.mir", "selected.mir", "relaxed.mir",
              "direct.mir", "reset-selected.o", "reset.o", "exchange-raw.ll", "exchange.ll",
              "exchange-opt.ll", "exchange.o"]
    return {"scope": "Offline queue and progress supervisor. Scripted callback inputs, no actual driver.",
            "blood": pins["blood"], "blood-esp": REV, "tools": pins["tools"],
            "sources": {str(k.relative_to(ROOT)): digest(k.read_bytes()) for k in sorted(paths)},
            "shared": hashes(out, shared), "profiles": profiles}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blood_esp", type=Path)
    parser.add_argument("tag")
    args = parser.parse_args()
    print(json.dumps(build(args.blood_esp.resolve(), args.tag), indent=2))
