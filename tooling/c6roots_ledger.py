"""Reconcile Blood frontend operations, LLVM selection and the actual loaded bytes."""
import argparse
import json
import re
from collections import Counter
from io import BytesIO
from pathlib import Path
from subprocess import check_output
from tempfile import TemporaryDirectory

import build_c6 as old
import build_c6roots as build
import c6_ledger as control
from c6failure_abi import REASONS, STORE, expose
from elf_ledger import (
    BASE,
    MMIO,
    REPORT,
    ROOT,
    Ledger,
    definitions,
    digest,
    functions,
    layout,
    relocate,
    require,
    sites,
)
from elftools.elf.elffile import ELFFile
from flight_ledger import sections
from network_ledger import FAIL, RO, SUPPORT

RECORD = old.DOC / "c6-roots.json"
EXTRA = ("blood_std", "blood_sram", "blood_cpu", "blood_address", "blood_fault")
DIRECT = ("direct-owned", "direct-arrival", "direct-inherited", "witness", "signal", "beacon")


def originals():
    """Use the old byte assignments as a cross-check, never as attribution."""
    table = {i["variant"]: i for i in json.loads(REPORT.read_bytes())["images"]}
    for name in DIRECT:
        pin = json.loads((old.DOC / (name+".json")).read_bytes())
        table[pin["variant"]] = pin
    for name, path in {**old.PINS, **build.services.PINS}.items():
        pin = json.loads(path.read_bytes())
        table[name] = dict(pin["ledger"], elf_sha256=pin["sha256"][build.STEMS[name]+".elf"])
    return table


def replay_service(out, profile, stem, inputs):
    """Independent re-link for the two different public ABI surfaces."""
    def match(name, *args):
        require(check_output([*args, "-o", "-"], cwd=out) == (out / name).read_bytes(), "replay: "+name)

    store = profile == "store"
    flags = ["-mtriple=riscv32-unknown-none-elf", "-mattr="+build.FEATURES, "-target-abi=ilp32", "-O2"]
    labels = ["park"] if store else control.LABELS
    if store:
        exports = build.STORE_EXPORTS
        require(build.services.bind_copy((out / "copy.ll").read_text()) ==
                (out / "moves.ll").read_text(), "store copy ABI")
    else:
        exports = build.services.port.EXPORTS
        flags.append("--riscv-min-jump-table-entries=65536")
        parts = [f"part-{i}.ll" for i in range(4)]
        match("ether.ll", "llvm-link", *parts, "-S")
        build.services.network_abi(check_output(["opt", "-passes=verify", "-S", "linked.bc", "-o", "-"],
                                                cwd=out, text=True))
    require(all(" asm " not in (out / n).read_text() for n in inputs), "inline assembly")
    match("linked.bc", "llvm-link", *inputs)
    match("machine.ll", "opt", "-internalize-public-api-list="+exports,
          "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify", "linked.bc", "-S")
    match("raw.mir", "llc", *flags, "-stop-after=finalize-isel", "machine.ll")
    match("relaxed.mir", "llc", *flags, "-start-after=finalize-isel", "-stop-after=branch-relaxation",
          "selected.mir")
    match("selected.o", "llc", *flags, "-start-after=branch-relaxation", "direct.mir", "-filetype=obj")
    match(stem+".elf", "ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined", "--fatal-warnings",
          "-T", "ram.ld", "machine.o")
    require(check_output(["llvm-objcopy", *("--globalize-symbol="+s for s in labels), "selected.o", "-"],
                         cwd=out) == (out / "machine.o").read_bytes(), "symbol export")
    for name, args in (("disassembly.txt", ["llvm-objdump", "-d"]), ("symbols.txt", ["llvm-nm", "-n", "-S"])):
        require(check_output([*args, stem+".elf"], cwd=out).strip()+b"\n" == (out / name).read_bytes(),
                "service listing: "+name)
    for name in ("machine.o", stem+".elf"):
        require(not check_output(["llvm-nm", "-u", name], cwd=out).strip(), "unresolved service dependency")


def store_sections(mapping, obj, elf, code):
    """The no-device store sample is linked at 1 MiB, not C6 SRAM."""
    base = 0x100000
    names = [".text.start", ".text", ".flash.text", ".text.unlikely."]
    rows = re.findall(r"^ *(\w+)\s+(\w+)\s+(\w+)\s+(\d+)\s+(\S+):\((\S+)\)$", mapping, re.MULTILINE)
    inputs = [("machine.o", n) for n in names+[".stack"]]
    metadata = [".riscv.attributes", ".comment", ".symtab", ".shstrtab", ".strtab"]
    require([r[-2:] for r in rows] == inputs+[("<internal>", n) for n in metadata], "store inputs")
    for addr, phys, size, alignment, _, section in rows[len(inputs):]:
        part = elf.get_section_by_name(section)
        require(part is not None and not part["sh_flags"] & 2 and
                int(addr, 16) == int(phys, 16) == part["sh_addr"] == 0 and
                int(size, 16) == part["sh_size"] and int(alignment) == part["sh_addralign"],
                "store non-loadable metadata")
    expected = {s.name for s in obj.iter_sections() if s["sh_flags"] & 4 and s["sh_size"]}
    require(expected == set(names), "extra store code")
    pc = base
    offsets = {}
    for addr, phys, size, alignment, name, section in rows[:len(inputs)]:
        part = obj.get_section_by_name(section)
        require(int(size, 16) == part["sh_size"] and int(alignment) == part["sh_addralign"], "store section")
        if section == ".stack":
            require(int(addr, 16) == int(phys, 16) == 0x102000 and part["sh_size"] == 49152,
                    "wrong stack location")
        else:
            require(int(addr, 16) == int(phys, 16) == pc, "store placement")
            offsets[name, section] = pc
            pc += part["sh_size"]
    require(pc == base+len(code), "incomplete store code")
    service_sections(obj, elf, offsets, code, None)


def service_sections(obj, elf, offsets, code, ro):
    """No trap symbol relocation: both address immediates come from the frontend."""
    base, jump = (0x100000, 4) if ro is None else (BASE, 60)
    if ro is not None:
        require(obj.get_section_by_name(".rodata").data() == ro, "unmatched constant data")
    symbols = elf.get_section_by_name(".symtab")
    expected = {".rela"+s for _, s in offsets}
    require(all(s.name in expected for s in obj.iter_sections(type="SHT_RELA")), "foreign relocations")
    calls = []
    for (name, section), start in offsets.items():
        require(name == "machine.o", "additional object")
        buf = bytearray(obj.get_section_by_name(section).data())
        rel = obj.get_section_by_name(".rela"+section)
        if rel:
            table = obj.get_section(rel["sh_link"])
            for row in rel.iter_relocations():
                kind, off = row["r_info_type"], row["r_offset"]
                sym = table.get_symbol(row["r_info_sym"]).name
                dest, = symbols.get_symbol_by_name(sym)
                target = dest["st_value"]
                require(row["r_addend"] == 0, "relocation addend")
                if kind in (26, 27):
                    require(ro is not None and (sym.startswith("qconst_val_") or
                            sym == ".Lswitch.table.wifi_rt_on_event") and RO <= target < RO+len(ro),
                            "non-constant address relocation")
                    mask, opcode, value = ((0xfffff000, 0x37, target+2048) if kind == 26
                                           else (0xfff00000, 0x13, target << 20))
                    word = int.from_bytes(buf[off:off+4], "little")
                    require(off+4 <= len(buf) and word & 127 == opcode and not word & mask, "address opcode")
                    buf[off:off+4] = (word | (value & mask)).to_bytes(4, "little")
                else:
                    require(kind in (17, 19) and dest["st_info"]["type"] == "STT_FUNC", "non-call relocation")
                    if kind == 17:
                        calls.append((start+off, sym))
                    relocate(buf, off, start+off, kind, sym, target)
        require(buf == code[start-base:start-base+len(buf)], "relocation mismatch")
    require(calls == [(base+jump, "esp_app_main")], "reset call")


def source_ops(out, profile, sym, machine):
    """Derive CSR tuples and the instruction fences from pre-selection Blood IR."""
    ops = []
    vector, top = sym.get("trap"), sym["__stack_top"]
    names = ["_start.ll"]
    if profile not in (*build.NETWORK, "store"):
        names.append("policy.ll")
    if profile != "store":
        names.append("capture.ll")
    for name in names:
        ir = (out / name).read_text()
        for op, params in re.findall(r"call [^@\n]*@__blood_c6_(\w+)\(([^)]*)\)", ir):
            args = [s.split()[-1] for s in params.split(", ")] if params else []
            # CSRRCI, CSRRW and CSRRS: (funct3, csr, rs1/zimm, rd).
            if op == "clear_bits":
                csr, field = map(int, args)
                ops.append((7, csr, field, 0))
            elif op == "write":
                csr, value, label = map(int, args)
                require((value, label) in ((0, 0), (vector, 1)), "vector value differs from linked trap")
                ops.append((1, csr, 10 if value else 0, 0))
            elif op == "snapshot":
                csr, reg, label = map(int, args)
                require(label == (2 if reg == 7 else 0), "capture checkpoint")
                ops.append((2, csr, 0, reg))
            elif op == "read":
                csr, = map(int, args)
                ops.append((2, csr, 0, 11 if name == "_start.ll" else 10))
            elif op == "stack":
                require(name == "_start.ll" and int(args[1]) == top-sym["stack"], "stack reservation")
            else:
                require(op == "fence_instruction" and not args, "unknown CPU primitive")
                ops.append("fence.i")
        if vector is not None and (name == "_start.ll" or name == "policy.ll" and profile in build.SUPERVISED):
            require(len(re.findall(r"icmp ne i32 %\w+, "+str(vector)+r"$", ir, re.MULTILINE)) == 1, "vector readback")
        if name == "_start.ll":
            require(ir.count("call i8 () @esp_app_main()") == 1 and
                    ir.count("call void (i32, i32) @__blood_c6_stack(") == 1, "missing reset operation")
    require(re.findall(r"call void @llvm.write_register.i32\(metadata !\d+, i32 (\d+)\)", machine)
            == [str(top)] and '!"sp"' in machine, "not the linked stack")
    return ops


def classify(out, profile, elf, ledger, code, inputs):
    sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
    funcs = functions(elf)
    base = elf["e_entry"]
    machine = (out / "machine.ll").read_text()
    mir = (out / "direct.mir").read_text()
    network = profile in build.NETWORK
    store = profile == "store"
    stops = set(build.services.HOOKS) if store else FAIL if network else set()
    bus = {"rv_read8", "rv_write8"} if store else SUPPORT-FAIL if network else MMIO
    roots = set().union(*(definitions((out / f).read_text()) for f in inputs if f != "sram.ll"))
    require(funcs.keys() == definitions(machine) and not roots & bus and funcs.keys()-roots == bus,
            "untraceable optimized function")
    require(not re.search(r"Pseudo(?:CALL|TAIL).*@(?:__c6op_|__blood_c6_)", mir)
            and "INLINEASM" not in mir and " asm " not in machine and
            machine.count(" volatile ") == (5 if network else 2), "assembly, residual primitive or volatile drift")
    if store:
        require(sym["done"] == sym["park"] == base+8 and sym["stack"] == 0x102000, "store entry")
    else:
        require(sym["trap"] % 256 == 0 and sym["abi_entry"] == base+24 and
                sym["fault_park"] == sym["trap"]+12, "CPU boundary")
    top = sym["__stack_top"]
    stack = sym["park"]-8
    vector_sites = set() if store else {base+12}
    if profile in build.SUPERVISED:
        reads = [int(m, 16) for m in re.findall(r"^([0-9a-f]+):\s+\w+\s+csrr\s+a0, mtvec$",
                                                (out / "disassembly.txt").read_text(), re.MULTILINE)]
        site, = reads
        vector_sites.add(site+4)

    def word(pc):
        return int.from_bytes(code[pc-base:pc-base+4], "little")

    for pc in vector_sites:
        hi, lo = word(pc), word(pc+4)
        reg = (hi >> 7) & 31
        require(hi & 127 == 0x37 and reg and lo & 0x707f == 0x13 and
                (lo >> 15) & 31 == reg == (lo >> 7) & 31 and
                (hi & ~4095)+(lo >> 20)-(4096 if lo >> 31 else 0) == sym["trap"], "vector immediate")
    require(word(stack) & 4095 == (2 << 7) | 0x37 and word(stack) & ~4095 == top, "stack immediate")
    address = {pc+d for pc in vector_sites for d in (0, 4)} | {stack}
    ops, faults = [], set()
    rows = {int(m[1], 16): (bytes.fromhex(m[2])[::-1], m[3]) for m in re.finditer(
        r"^ *([0-9a-f]+):\s+([0-9a-f]{4,8})\s+(\S+)", (out / "disassembly.txt").read_text(), re.MULTILINE)}
    for name, (start, size, _) in sorted(funcs.items(), key=lambda x: x[1][0]):
        pc = start
        while pc < start+size:
            data, op = rows[pc]
            require(pc+len(data) <= start+size and code[pc-base:pc-base+len(data)] == data, "decode mismatch")
            value = int.from_bytes(data, "little")
            if name in stops:
                require(size == 2 and value == 0 and op == "unimp", "failure is not a single trap")
                faults.add(name)
                owner = "blood_fault"
            elif pc in address:
                owner = "blood_address"
            elif op.startswith("csr"):
                require(value & 127 == 0x73, "not a system instruction")
                ops.append(((value >> 12) & 7, value >> 20, (value >> 15) & 31, (value >> 7) & 31))
                owner = "blood_cpu"
            elif op == "fence.i":
                require(value == 0x100f, "instruction fence")
                ops.append(op)
                owner = "blood_cpu"
            elif name == "_start" and op == "jal":
                require(pc == stack+4 and value & 4095 == 0xef, "reset transfer")
                owner = "blood_cpu"
            elif name in bus or (network and pc == base+46):
                owner = "blood_sram"
            else:
                owner = "blood_std" if name.startswith("blood$std.") else "blood_root"
            ledger.assign(pc, len(data), owner)
            pc += len(data)
    require(ops == source_ops(out, profile, sym, machine), "firmware operands do not match the selected instructions")
    require(faults == stops and
            machine.count("call void @llvm.trap()") == len(faults), "failure body count")
    return ledger.finish()


def inspect_one(out, profile, pin, selector):
    stem = build.STEMS[profile]
    inputs = build.INPUTS[profile]
    if profile in build.services.PINS:
        replay_service(out, profile, stem, inputs)
    else:
        control.replay(out, "duet" if profile == "duet" else "flight", stem)

    def repeat(op, before, after):
        require(check_output([selector, op], input=(out / before).read_bytes()) ==
                (out / after).read_bytes(), "Blood selector drift: "+after)

    repeat("reset", "_start.ll", "reset.ll")
    if profile != "store":
        repeat("ops", "capture.ll", "trap.ll")
    repeat("early", "raw.mir", "selected.mir")
    repeat("late", "relaxed.mir", "direct.mir")
    if profile in (*build.NETWORK, "store"):
        reasons = STORE if profile == "store" else REASONS
        require(expose((out / "assertions.ll").read_text(), reasons) == (out / "failures.ll").read_text(),
                "compiler failure body not preserved")
    else:
        repeat("ops", "policy.ll", "esp_app_main.ll")
    before, obj, elf = (ELFFile(BytesIO((out / n).read_bytes())) for n in ("selected.o", "machine.o", stem+".elf"))

    def allocated(e):
        return [(s.name, s["sh_flags"], s["sh_size"], s.data()) for s in e.iter_sections() if s["sh_flags"] & 2]

    require(allocated(before) == allocated(obj), "symbol export changed data")
    ledger = Ledger(elf, EXTRA)
    base = {"flight": BASE+0x60000, "store": 0x100000}.get(profile, BASE)
    code = ledger.parts[base]
    expected = {**build.SUPERVISED, **control.TEXT,
                "wake": "388894d22036b0956fa3c94997b9ff77a89cdc3443cc756e1dd704a47e4af46f",
                "store": "d5ef7c392b4d9107f1226f4ac7646f3117c41c965c8684ea9dde189534901253"}[profile]
    require(elf["e_entry"] == base and digest(code) == expected and elf.get_section_by_name(".text").data() == code,
            "executable identity")
    mapping = (out / (stem+".map")).read_text()
    loads = [(s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_memsz"], s.data())
             for s in elf.iter_segments(type="PT_LOAD")]
    target = [(base, base, 5, len(code), code)]
    if profile == "flight":
        sections(obj, elf, mapping, ledger, code)
    elif profile == "store":
        store_sections(mapping, obj, elf, code)
        target.append((0x102000, 0x102000, 6, 49152, b""))
    else:
        offsets = layout(mapping, {"machine.o": obj}, ledger)
        if profile in build.NETWORK:
            ro = b"\xff"*10 + bytes(4)
            if profile == "wake":
                ro += bytes.fromhex("0000 02000000 03010000 02000000")
            length = 0x42000 if profile == "duet" else 0x26000
            target.extend([(RO, RO, 4, len(ro), ro), (BASE+65536, BASE+65536, 6, length, b"")])
            service_sections(obj, elf, offsets, code, ro)
        else:
            require(sites({"machine.o": obj}, offsets, code, elf) == (set(), {BASE+36}), "entry relocation")
    if profile == "flight" or profile in build.SUPERVISED:
        target.append((base+49152, base+49152, 6, 16384, b""))
    require(loads == target, "unreviewed segment")
    report = classify(out, profile, elf, ledger, code, inputs)
    then, now = pin["bytes"], report["bytes"]
    require(not any(now[k] for k in ("glue", "assembly", "c_runtime", "vendor", "unknown")), "unowned code")
    if profile == "store":
        require(report["rx"] == 3818 and not now["alignment"] and
                (now["blood_fault"], now["blood_address"], now["blood_sram"], now["blood_cpu"]) ==
                (6, 4, 12, 4), "store support")
    else:
        require(now["blood_cpu"] == then["assembly"] and
                now["blood_fault"]+now["blood_address"]+now["blood_sram"] == then["glue"] and
                all(now[k] == then.get(k, 0) for k in ("alignment", "blood_std", "blood_root")), "byte delta")
    artifacts = [*inputs, "_start.ll", "ram.ld", "linked.bc", "machine.ll", "raw.mir", "selected.mir",
                 "relaxed.mir", "direct.mir", "selected.o", "machine.o", stem+".map",
                 stem+".elf", "disassembly.txt", "symbols.txt"]
    artifacts.append("copy.ll" if profile == "store" else "capture.ll")
    artifacts.append("assertions.ll" if profile in (*build.NETWORK, "store") else "policy.ll")
    if profile == "wake":
        artifacts.extend(f"part-{i}.ll" for i in range(4))
    return {"reference_elf": pin["elf_sha256"], "text": digest(code), "ledger": report,
            "sha256": {n: digest((out / n).read_bytes()) for n in artifacts}}


def inspect(folder):
    names = build.INPUTS
    require(json.loads((folder / "link-inputs.json").read_bytes()) == names, "wrong input list")
    originals_by_name = originals()
    reports = {}
    with TemporaryDirectory(dir=folder.parent) as d:
        selector, access = Path(d)/"target", Path(d)/"bus"
        build.run("blood", "build", "c6target.main", "--release", "-o", selector, cwd=build.TARGET)
        build.run("blood", "build", "c6isel.main", "--release", "-o", access, cwd=old.DRIVER)
        bus = check_output([access, "bus"], input=(folder / "source.ll").read_bytes())
        require(bus == (folder / "sram.ll").read_bytes(), "accessor drift")
        for profile in names:
            out = folder / profile
            require((out / "sram.ll").read_bytes() == bus, "different bus")
            reports[profile] = inspect_one(out, profile, originals_by_name[profile], selector)
    paths = [*build.BOOT.rglob("*.blood"), *build.TARGET.glob("*.blood"), *old.DRIVER.glob("*.blood"),
             *old.BUS.glob("*.blood"), *build.supervised["SOURCE"].rglob("*.blood"),
             *old.PINS.values(), *build.services.PINS.values(), build.BOOT / "store/ram.ld",
             ROOT / "runtime/moves/package.blood", REPORT, *(old.DOC/(f+".json") for f in DIRECT)]
    paths += [ROOT / "tooling" / (k+".py") for k in ("c6failure_abi", "build_c6roots", "build_c6", "c6_ledger",
                                                     "c6_services", "c6roots_ledger")]
    pair = Counter()
    for k in ("flight", "duet"):
        pair.update(reports[k]["ledger"]["bytes"])
    return {"scope": "Separate offline C6 programs. ROM, radio and host tools excluded. CPU operations need c6target.",
            "pair": dict(pair), "sources": {str(f.relative_to(ROOT)): digest(f.read_bytes()) for f in sorted(paths)},
            "accessor": digest((folder / "source.ll").read_bytes()), "profiles": reports}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = inspect(args.folder.resolve())
    text = json.dumps(data, indent=2)+"\n"
    if args.check:
        require(text == RECORD.read_text(), "different Blood root ledger")
        print(len(data["profiles"]), "programs:", data["pair"])
    else:
        print(text, end="")
