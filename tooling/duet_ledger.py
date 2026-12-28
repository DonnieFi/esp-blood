"""Check the two-stack layout, reconstruct relocations and assign each RX byte once."""
from collections import Counter
from io import BytesIO
import re
from subprocess import check_output

from elftools.elf.elffile import ELFFile

from elf_ledger import BASE, Ledger, layout, require, transfers
from network_ledger import FAIL, RO, STACK, SUPPORT, relocate_all, validate_inputs

TOP, END = BASE + 0x50000, BASE + 0x52000


def inspect(out):
    elf, obj = [ELFFile(BytesIO((out / f).read_bytes())) for f in ("duet.elf", "machine.o")]
    ledger = Ledger(elf, ("blood_std",))
    code = ledger.parts[BASE]
    ro = elf.get_section_by_name(".rodata").data()
    require(elf["e_entry"] == BASE and elf.get_section_by_name(".text").data() == code, "entry/text")
    loads = [(s["p_vaddr"], s["p_paddr"], s["p_flags"], s["p_memsz"], s.data())
             for s in elf.iter_segments(type="PT_LOAD")]
    require(loads == [(BASE, BASE, 5, len(code), code), (RO, RO, 4, len(ro), ro),
                      (STACK, STACK, 6, END-STACK, b"")], "expected code, constants and workspace only")
    require(0 < len(code) <= RO-BASE and 0 < len(ro) <= STACK-RO
            and set(ro) <= {0, 255}, "constant layout")
    for name, lo, hi in ((".stack", STACK, TOP), (".wire", TOP, END)):
        s = elf.get_section_by_name(name)
        require(s["sh_type"] == "SHT_NOBITS" and s["sh_addr"] == lo and s["sh_size"] == hi-lo,
                "wrong reservation")
    offsets = layout((out / "duet.map").read_text(), {"machine.o": obj}, ledger)
    relocate_all(obj, elf, offsets, code, ro)
    ir = (out / "machine.ll").read_text()
    funcs = validate_inputs(out, elf, obj, offsets, ir)
    require(funcs["_start"][:2] == (BASE, 68) and funcs["trap"][0] % 256 == 0, "vector layout")
    require(not any(n.startswith(("wifi_", "lab_")) for n in funcs), "unexpected external ABI")

    # Match every startup instruction other than the two trap-address relocations
    # and the call, which relocate_all has already reconstructed.
    words = (0x30047073, 0x30401073, 0x100F, None, None, 0x30551073, 0x305025F3, 0x02A59363)
    for i, w in enumerate(words):
        if w is not None:
            require(code[4*i:4*i+4] == w.to_bytes(4, "little"), "unexpected startup")
    scrub = (0x40811537, 0x408525B7, 0x15FD, 0x00A5E763, 0x00052023, 0x0511, 0xFEA5FDE3, 0x40850137)
    require(code[32:60] == b"".join(w.to_bytes(2 if w < 65536 else 4, "little") for w in scrub)
            and code[64:68] == b"\x01\xa0"*2, "scrub range, stack or parks")

    dis = check_output(["llvm-objdump", "-d", "duet.elf"], cwd=out).decode()
    require(dis.strip() == (out / "disassembly.txt").read_text().strip(), "disassembly drift")
    rows = {}
    for m in re.finditer(r"^([0-9a-f]+):\s+([0-9a-f]{4,8})\s+(\S+)(.*)", dis, re.M):
        pc = int(m[1], 16)
        require(pc not in rows, "repeated instruction")
        rows[pc] = bytes.fromhex(m[2])[::-1], m[3], m[4]
    decoded, inline = {}, Counter()
    for name, (start, size, _) in funcs.items():
        pc = start
        while pc < start+size:
            word, op, args = rows[pc]
            width = len(word)
            require(width == (4 if word[0] & 3 == 3 else 2) and pc+width <= start+size and
                    code[pc-BASE:pc-BASE+width] == word, "instruction bytes or width")
            require(not re.search(r"\b(gp|tp)\b", args.partition("<")[0]), "global/thread pointer")
            if name in FAIL:
                require(size == 2 and word == bytes(2) and op == "unimp", "unexpected fail stub")
            else:
                decoded[pc] = rows[pc]
            if op.startswith("csr") or op == "fence.i" or pc == BASE+60:
                require(name in {"_start", "trap"} and width == 4, "unaccounted assembly")
                inline[op] += 1
                kind = "assembly"
            elif name in SUPPORT or pc-BASE in (12, 16, 46, 56):
                kind = "glue"
            elif name.startswith("blood$std."):
                kind = "blood_std"
            else:
                kind = "blood_root"
            ledger.assign(pc, width, kind)
            pc += width
    asm = re.findall(r' asm sideeffect "([a-z.]+)', ir)
    require(inline == Counter(asm) and len(asm) == 9, "inline assembly accounting")
    transfers({pc for pc, _, _ in funcs.values()}, decoded)
    return {**ledger.finish(), "rodata": len(ro), "stack_reservation": TOP-STACK, "wire": END-TOP}
