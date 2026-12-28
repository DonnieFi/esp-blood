"""Check and attribute the file-backed executable bytes of the network probe."""
from collections import Counter
from io import BytesIO
import re

from elftools.elf.elffile import ELFFile
from elf_ledger import BASE, MMIO, Ledger, definitions, functions, layout, relocate, require, transfers

RO, STACK, TOP = BASE + 0xC000, BASE + 0x10000, BASE + 0x30000
FAIL = {f"__blood_trap_{name}_id" for name in ("bounds_check", "integer_overflow", "requires_violation")}
SUPPORT = MMIO | FAIL | {"rv_read8", "rv_write8"}


def relocate_all(obj, elf, offsets, code, constants):
    """Reconstruct code from the only object. Data are constant arrays, never indirect branches."""
    symbols = elf.get_section_by_name(".symtab")
    require(obj.get_section_by_name(".rodata").data() == constants and not obj.get_section_by_name(".rela.rodata"),
            "unexpected constant relocations")
    expected = {".rela" + s for _, s in offsets}
    for sec in obj.iter_sections(type="SHT_RELA"):
        require(sec.name in expected, "unknown relocations")
    vector, entries = set(), set()
    for (name, section), start in offsets.items():
        require(name == "machine.o", "foreign object")
        buf = bytearray(obj.get_section_by_name(section).data())
        rel = obj.get_section_by_name(".rela" + section)
        if rel:
            table = obj.get_section(rel["sh_link"])
            for row in rel.iter_relocations():
                kind, off = row["r_info_type"], row["r_offset"]
                sym = table.get_symbol(row["r_info_sym"]).name
                dest, = symbols.get_symbol_by_name(sym)
                target = dest["st_value"]
                require(row["r_addend"] == 0, "unexpected addend")
                if sym == "trap":
                    require(kind in (26, 27), "unexpected trap link")
                    vector.add(start + off)
                elif sym.startswith("qconst_val_"):
                    require(RO <= target < RO + len(constants) and kind in (26, 27), "unexpected constant reference")
                    # Reconstruct the high/low immediates from the read-only address.
                    word = int.from_bytes(buf[off:off+4], "little")
                    mask, opcode, bits = ((0xfffff000, 0x37, target + 2048) if kind == 26
                                          else (0xfff00000, 0x13, target << 20))
                    require(off + 4 <= len(buf) and word & 127 == opcode and not word & mask,
                            "constant address opcode")
                    buf[off:off+4] = (word | (bits & mask)).to_bytes(4, "little")
                    continue
                elif sym == "esp_app_main" and kind == 17:
                    entries.add(start + off)
                else:
                    require(kind == 19 and dest["st_info"]["type"] == "STT_FUNC", "unexpected code reference")
                relocate(buf, off, start + off, kind, sym, target)
        require(buf == code[start-BASE:start-BASE+len(buf)], "relocation mismatch")
    require(vector == {BASE + 12, BASE + 16} and entries == {BASE + 60}, "reset boundary")


def validate_inputs(out, elf, obj, offsets, ir):
    inputs = [(out / f"{name}.ll").read_text() for name in ("_start", "ether", "trap", "moves", "globals")]
    require(all(" asm " not in s and "thread_local" not in s for s in inputs), "unexpected user code")
    origins = set.union(*(definitions(s) for s in inputs))
    require({"memcpy", "memset", "_start", "esp_app_main", "trap"} <= origins, "missing roots")
    require(all(n in {"memcpy", "memset", "_start", "esp_app_main", "trap"} or
                n.startswith(("blood$ether_ether.", "blood$blood_net_blood_net.", "blood$std."))
                for n in origins), "untraced root")
    require(not origins & SUPPORT and definitions(ir) - origins == SUPPORT, "untraced glue")
    declarations = re.findall(r"(?m)^declare .*?@(\S+?)\(", ir)
    intrinsics = {"lifetime.start.p0", "lifetime.end.p0", "memcpy.p0.p0.i64", "memset.p0.i64",
                  "assume", "uadd.with.overflow.i64", "write_register.i32", "trap",
                  "experimental.noalias.scope.decl", "umin.i32", "umin.i64", "umax.i16", "umin.i16"}
    require(set(declarations) <= {"llvm." + s for s in intrinsics}, "unexpected external")
    require([s.split()[0] for s in ir.splitlines() if s.startswith("@") and " global " in s] == ["@stack"],
            "unexpected writable global")
    funcs = functions(elf)
    incoming = functions(obj)
    require(funcs.keys() == incoming.keys() == definitions(ir), "function coverage")
    for name, (offset, size, sec) in incoming.items():
        require(funcs[name] == (offsets["machine.o", sec] + offset, size, ".text"), "function placement")
    require(any(".NetStack.poll_" in name for name in funcs), "no poll")
    # DHCP alloc_slot returns an index in the pinned 16-entry lease array.
    candidates = {n for n in funcs if re.search(r"alloc|free|heap|_rt\.", n)}
    require(candidates == {"blood$blood_net_blood_net.DhcpServer.alloc_slot$379359b4ac46fa7eed99bc63c0456751"},
            "unexpected runtime dependency")
    return funcs


def inspect(out):
    elf, obj = [ELFFile(BytesIO((out / name).read_bytes())) for name in ("net.elf", "machine.o")]
    ledger = Ledger(elf, ("blood_std",))
    code = ledger.parts[BASE]
    constants = elf.get_section_by_name(".rodata").data()
    require(elf["e_entry"] == BASE and elf.get_section_by_name(".text").data() == code, "entry/text")
    loads = [(s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_memsz"], s.data())
             for s in elf.iter_segments(type="PT_LOAD")]
    require(loads == [(BASE, BASE, 5, len(code), code), (RO, RO, 4, len(constants), constants),
                      (STACK, STACK, 6, TOP-STACK, b"")], "expected RX, R and stack only")
    require(0 < len(code) <= RO-BASE and 0 < len(constants) <= STACK-RO and
            set(constants) <= {0, 255}, "constant layout")
    offsets = layout((out / "net.map").read_text(), {"machine.o": obj}, ledger)
    relocate_all(obj, elf, offsets, code, constants)
    ir = (out / "machine.ll").read_text()
    funcs = validate_inputs(out, elf, obj, offsets, ir)
    rows = {}
    for m in re.finditer(r"^([0-9a-f]+):\s+([0-9a-f]{4,8})\s+(\S+)(.*)", (out / "disassembly.txt").read_text(), re.M):
        pc = int(m[1], 16)
        require(pc not in rows, "repeated instruction")
        rows[pc] = bytes.fromhex(m[2])[::-1], m[3], m[4]
    require(funcs["_start"][:2] == (BASE, 68) and funcs["trap"][0] % 256 == 0, "vector layout")
    # Mask, clear, fence, vector, readback, branch, SP and one call, then the two parks.
    prefix = [0x30047073, 0x30401073, 0x100F, None, None, 0x30551073, 0x305025F3, 0x02A59363]
    for index, word in enumerate(prefix):
        if word is not None:
            require(rows[BASE + 4*index][0] == word.to_bytes(4, "little"), "reset sequence")
    # Stackless [STACK + 4096, TOP) loop; exactly one volatile SW, then SP.
    init = [0x40811537, 0x408305B7, 0x15FD, 0x00A5E763, 0x00052023, 0x0511, 0xFEA5FDE3, 0x40830137]
    require(code[32:60] == b"".join(w.to_bytes(2 if w < 65536 else 4, "little") for w in init),
            "unexpected early memory operation")
    require(code[64:68] == b"\x01\xa0"*2, "missing parks")
    decoded, inline = {}, Counter()
    for name, (start, size, _) in funcs.items():
        pc = start
        while pc < start + size:
            word, op, args = rows[pc]
            n = len(word)
            require(n == (4 if word[0] & 3 == 3 else 2) and pc+n <= start+size and
                    code[pc-BASE:pc-BASE+n] == word, "instruction bytes or width")
            require(not re.search(r"\b(gp|tp)\b", args.partition("<")[0]), "global/thread pointer")
            if name in FAIL:
                # Deliberately illegal two-byte hard stops are not normal control flow.
                require(size == 2 and word == bytes(2) and op == "unimp", "unexpected fail stub")
            else:
                decoded[pc] = rows[pc]
            if op.startswith("csr") or op == "fence.i" or pc == BASE + 60:
                require(name in {"_start", "trap"} and n == 4, "unaccounted assembly")
                inline[op] += 1
                kind = "assembly"
            elif name in SUPPORT or pc in (BASE + 12, BASE + 16, BASE + 46, BASE + 56):
                kind = "glue"
            elif name.startswith("blood$std."):
                kind = "blood_std"
            else:
                kind = "blood_root"
            ledger.assign(pc, n, kind)
            pc += n
    asm = re.findall(r' asm sideeffect "([a-z.]+)', ir)
    require(inline == Counter(asm) and len(asm) == 9, "inline assembly accounting")
    transfers({pc for pc, _, _ in funcs.values()}, decoded)
    return {**ledger.finish(), "rodata": len(constants), "stack_reservation": TOP-STACK}
