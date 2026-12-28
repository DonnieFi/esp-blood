"""Independent checks on the offline frame ABI and executable attribution."""
from collections import Counter
from io import BytesIO
import re
from struct import pack
from subprocess import check_output

from elftools.elf.elffile import ELFFile

from elf_ledger import BASE, ROOT, Ledger, definitions, functions, layout, relocate, require, transfers
from network_ledger import FAIL, RO, STACK, SUPPORT, TOP

END = TOP + 0x6000
TABLE = ".Lswitch.table.wifi_rt_on_event"
EXPECTED = {
    "wifi_rt_get_mac": ("void", ["ptr"]), "wifi_rt_on_event": ("void", ["i32", "ptr", "i32"]),
    "wifi_rt_now_ms": ("i64", []), "wifi_rt_poll_rx": ("i32", ["ptr", "i32"]),
    "wifi_rt_send_tx": ("i32", ["ptr", "i32"]), "wifi_rt_status": ("i32", []),
    "wifi_rt_rx_count": ("i32", []), "wifi_rt_rx_drops": ("i32", []), "wifi_rt_tx_count": ("i32", []),
    "lab_ingress": ("i32", ["ptr", "i32", "i32"]), "lab_begin": ("i32", ["i32"]),
    "lab_tick": ("i32", ["i32", "i32"]), "lab_complete": ("i32", ["i32"]),
}


def relink(out):
    """Reproduce the optimizer, RV32 lowering and single-object link from the reviewed IR."""
    check_only = (out / "esp_app_main.ll").exists()
    inputs = ["_start.ll", "esp_app_main.ll" if check_only else "ether.ll", "trap.ll", "moves.ll"]
    if not check_only:
        inputs.append("globals.ll")
    inputs.extend(["target.ll", "air.ll", ROOT / "firmware/supervised/control.ll", ROOT / "runtime/ether/support.ll"])
    exports = "_start,esp_app_main,trap,stack,esp_mmio_read32,esp_mmio_write32,memcpy,memset," + ",".join(sorted(EXPECTED))

    def reproduce(file, *command):
        actual = check_output([*command, "-o", "-"], cwd=out)
        require(actual == (out / file).read_bytes(), "replay drift: " + file)

    reproduce("linked.bc", "llvm-link", *inputs)
    reproduce("machine.ll", "opt", "-internalize-public-api-list=" + exports,
              "-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify", "linked.bc", "-S")
    reproduce("machine.o", "llc", "-mtriple=riscv32-unknown-none-elf", "-mattr=+m,+a,+c,+zicsr,+zifencei",
              "-target-abi=ilp32", "-O2", "--riscv-min-jump-table-entries=65536", "-filetype=obj", "machine.ll")
    linked = check_output(["ld.lld", "-m", "elf32lriscv", "--no-relax", "--no-undefined",
                           "--fatal-warnings", "-T", "ram.ld", "-o", "-", "machine.o"], cwd=out)
    require(linked == (out / "air.elf").read_bytes(), "air link drift")
    for file, command in (("symbols.txt", ["llvm-nm", "-n", "-S"]),
                          ("disassembly.txt", ["llvm-objdump", "-d"])):
        require(check_output([*command, "air.elf"], cwd=out).strip() == (out / file).read_bytes().strip(),
                "unreproducible disassembly or symbols")


def relocations(elf, obj, offsets, text, ro):
    symbols = elf.get_section_by_name(".symtab")
    require(obj.get_section_by_name(".rodata").data() == ro, "unexpected constants")
    switch, = symbols.get_symbol_by_name(TABLE)
    index = switch["st_value"] - RO
    require(0 <= index <= len(ro)-12 and switch["st_size"] == 12
            and ro[index:index+12] == pack("<III", 2, 259, 2)
            and set(ro[:index]+ro[index+12:]) <= {0, 255}, "bad status table or stack constants")
    allowed = {".rela" + sec for _, sec in offsets}
    require(all(s.name in allowed for s in obj.iter_sections(type="SHT_RELA")), "foreign relocations")
    fixed = set()
    for (name, section), addr in offsets.items():
        require(name == "machine.o", "unexpected object")
        data = bytearray(obj.get_section_by_name(section).data())
        rel = obj.get_section_by_name(".rela" + section)
        if rel:
            table = obj.get_section(rel["sh_link"])
            for row in rel.iter_relocations():
                kind, off = row["r_info_type"], row["r_offset"]
                sym = table.get_symbol(row["r_info_sym"]).name
                target, = symbols.get_symbol_by_name(sym)
                dest = target["st_value"]
                require(row["r_addend"] == 0, "unexpected addend")
                if sym == "trap":
                    require(kind in (26, 27), "not a trap address")
                    fixed.add(addr+off)
                elif sym == TABLE or sym.startswith("qconst_val_"):
                    require(RO <= dest < RO+len(ro) and kind in (26, 27), "bad data link")
                    # Exactly LUI + ADDI relocation shapes, never a pointer jump table.
                    word = int.from_bytes(data[off:off+4], "little")
                    mask, op, value = ((0xfffff000, 0x37, dest+2048) if kind == 26
                                       else (0xfff00000, 0x13, dest << 20))
                    require(off+4 <= len(data) and word & 127 == op and not word & mask, "data opcode")
                    data[off:off+4] = (word | (value & mask)).to_bytes(4, "little")
                    continue
                elif kind == 17 and sym == "esp_app_main":
                    fixed.add(addr+off)
                else:
                    require(kind == 19 and target["st_info"]["type"] == "STT_FUNC", "non-call relocation")
                relocate(data, off, addr+off, kind, sym, dest)
        require(data == text[addr-BASE:addr-BASE+len(data)], "relocation replay")
    require(fixed == {BASE+12, BASE+16, BASE+60}, "reset relocations")


def signature(ir, kind, name):
    (prefix, ret, args), = re.findall(r"(?m)^"+kind+r" ([^@\n]*?)(void|i\d+) @"+name+r"\(([^)]*)\)", ir)
    allowed = r"dso_local (?:(?:noundef|range\(i32 0, \d+\)) )*" if kind == "define" else ""
    require(re.fullmatch(allowed, prefix), "port calling convention")
    require(not re.search(r"\b(?:byval|sret|inreg|inalloca|nest|swiftself|signext|zeroext)\b", args),
            "port parameter attributes")
    return ret, [x.split()[0] for x in args.split(",") if x]


def calls(ir, name, sig):
    ret, args = sig
    for head in re.findall(r"(?m)^.*?\bcall ([^@\n]*)@"+name+r"\(", ir):
        require(head in {ret+" ", ret+" ("+", ".join(args)+") "}, "call-site convention")


def inspect(out):
    elf, obj = [ELFFile(BytesIO((out / f).read_bytes())) for f in ("air.elf", "machine.o")]
    ledger = Ledger(elf, ("blood_std",))
    code = ledger.parts[BASE]
    ro = elf.get_section_by_name(".rodata").data()
    require(elf["e_entry"] == BASE and len(code) <= RO-BASE
            and elf.get_section_by_name(".text").data() == code, "RX layout")
    loads = [(s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_memsz"], s.data())
             for s in elf.iter_segments(type="PT_LOAD")]
    require(loads == [(BASE, BASE, 5, len(code), code), (RO, RO, 4, len(ro), ro),
                      (STACK, STACK, 6, END-STACK, b"")], "unexpected permissions or region")
    for sec, addr, size in ((".stack", STACK, TOP-STACK), (".port", TOP, END-TOP)):
        s = elf.get_section_by_name(sec)
        require(s["sh_type"] == "SHT_NOBITS" and s["sh_addr"] == addr and s["sh_size"] == size,
                "missing reservation")
    offsets = layout((out / "air.map").read_text(), {"machine.o": obj}, ledger)
    relocations(elf, obj, offsets, code, ro)
    funcs = functions(elf)
    ir = (out / "machine.ll").read_text()
    origin = (out / "air.ll").read_text()
    check_only = (out / "esp_app_main.ll").exists()
    caller = (out / ("esp_app_main.ll" if check_only else "ether.ll")).read_text()
    sources = [origin, caller] + [(out / (s+".ll")).read_text() for s in ("_start", "trap", "moves")]
    require(all(" asm " not in s and "thread_local" not in s for s in sources), "unexpected root assembly")
    inputs = set.union(*(definitions(s) for s in sources))
    fixed = {"_start", "trap", "esp_app_main", "memcpy", "memset"} | EXPECTED.keys()
    require(fixed <= inputs and not inputs & SUPPORT and
            all(n in fixed or n.startswith(("blood$air_air.", "blood$ether_ether.",
                "blood$blood_net_blood_net.", "blood$std.")) for n in inputs), "unknown lowered root")
    require(funcs.keys() == functions(obj).keys() == definitions(ir) and fixed <= funcs.keys()
            and funcs.keys() - inputs <= SUPPORT, "function coverage")
    require(all(funcs[n] == (offsets["machine.o", sec]+i, length, ".text")
                for n, (i, length, sec) in functions(obj).items()), "function placement")
    require([s.split()[0] for s in ir.splitlines() if s.startswith("@") and " global " in s] == ["@stack"],
            "unexpected writable global")
    require(all(name.startswith("llvm.") for name in re.findall(r"(?m)^declare [^@\n]*@(\S+?)\(", ir)),
            "unresolved runtime call")
    for name, sig in EXPECTED.items():
        require(signature(origin, "define", name) == signature(ir, "define", name) == sig, "port ABI")
        if check_only or "@"+name+"(" in caller:
            require(signature(caller, "declare", name) == sig, "caller ABI")
            calls(caller, name, sig)
        calls(ir, name, sig)

    # Startup clears through the end of the new port, but SP stays below it.
    for offset, words in [(0, "30047073 30401073 0000100f"),
                          (20, "30551073 305025f3 02a59363 40811537 408365b7 15fd "
                               "00a5e763 00052023 0511 fea5fde3 40830137"),
                          (64, "a001 a001")]:
        b = b"".join(bytes.fromhex(w)[::-1] for w in words.split())
        require(code[offset:offset+len(b)] == b, "reset instructions")
    require(funcs["_start"][:2] == (BASE, 68) and funcs["trap"][0] % 256 == 0, "vector")
    rows = {}
    for m in re.finditer(r"^([0-9a-f]+):\s+([0-9a-f]{4,8})\s+(\S+)(.*)",
                         (out / "disassembly.txt").read_text(), re.M):
        pc = int(m[1], 16)
        require(pc not in rows, "repeated instruction")
        rows[pc] = bytes.fromhex(m[2])[::-1], m[3], m[4]
    decoded, inline = {}, Counter()
    for name, (a, size, _) in funcs.items():
        pc = a
        while pc < a+size:
            word, op, args = rows[pc]
            n = len(word)
            require(n == (4 if word[0] & 3 == 3 else 2) and pc+n <= a+size and
                    code[pc-BASE:pc-BASE+n] == word, "instruction encoding")
            require(not re.search(r"\b(gp|tp)\b", args.partition("<")[0]), "runtime dependency")
            if name in FAIL:
                require(size == 2 and word == bytes(2) and op == "unimp", "fail stub")
            else:
                decoded[pc] = rows[pc]
            if op.startswith("csr") or op == "fence.i" or pc == BASE+60:
                require(name in {"_start", "trap"} and n == 4, "untraced assembly")
                inline[op] += 1
                kind = "assembly"
            elif name in SUPPORT or pc in (BASE+12, BASE+16, BASE+46, BASE+56):
                kind = "glue"
            else:
                kind = "blood_std" if name.startswith("blood$std.") else "blood_root"
            ledger.assign(pc, n, kind)
            pc += n
    asm = re.findall(r' asm sideeffect "([a-z.]+)', ir)
    require(inline == Counter(asm) and len(asm) == 9, "inline assembly accounting")
    transfers({pc for pc, _, _ in funcs.values()}, decoded)
    return {**ledger.finish(), "rodata": len(ro), "stack_reservation": TOP-STACK,
            "port_reservation": END-TOP}
