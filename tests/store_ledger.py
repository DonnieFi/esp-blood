"""Reproduce the unchanged RAM NOR probe and independently account for its ELF."""
import json
import re
import sys
from io import BytesIO
from pathlib import Path
from struct import pack, unpack_from
from subprocess import check_output

from runtime_rv32 import ROOT
from store_cuts import PIN
from store_rv32 import PROBE, STORE, ELFFile, build, exercise, machine, rv, uc

sys.path.insert(0, str(ROOT / 'tooling'))
from elf_ledger import Ledger, definitions, digest, functions, relocate, require

SHARD = '0022-shard_0.ll'
ARTIFACTS = ('entry.ll', SHARD, 'linked.bc', 'firstlight.ll', 'entry.o', 'app.o', 'store.elf')
RECORD = PROBE / 'ledger.json'
FEATURES = '+m,+a,+c,+zicsr,+zifencei'
START = 0x100000
STACK = START+0xd000


def replay(folder, files):
    def compare(name, *cmd):
        require(check_output([*cmd, '-o', '-'], cwd=folder) == files[name], 'different '+name)

    compare('linked.bc', 'llvm-link', 'entry.ll', SHARD)
    compare('firstlight.ll', 'opt', '-internalize-public-api-list=esp_app_main',
            '-passes=verify,internalize,globaldce,default<Oz>,globaldce,verify', 'linked.bc', '-S')
    compare('app.o', 'llc', '-mtriple=riscv32-unknown-none-elf', '-mattr='+FEATURES,
            '-target-abi=ilp32', '-O2', '-filetype=obj', 'firstlight.ll')
    compare('entry.o', 'llvm-mc', '-triple=riscv32-unknown-none-elf', '-mattr='+FEATURES,
            '-filetype=obj', PROBE / 'entry.s')
    compare('store.elf', 'ld.lld', '-m', 'elf32lriscv', '--no-relax', '--no-undefined',
            '--fatal-warnings', '-T', PROBE / 'ram.ld', 'entry.o', 'app.o')
    imports = check_output(['llvm-nm', '-u', '--just-symbol-name', 'app.o'], cwd=folder).split()
    require(sorted(imports) == [b'__blood_trap_assertion_failed_id', b'__blood_trap_bounds_check_id',
                                b'__blood_trap_integer_overflow_id', b'memcpy']
            and not check_output(['llvm-nm', '-u', 'store.elf'], cwd=folder).strip(), 'unexpected import')


def sections(files):
    elf = ELFFile(BytesIO(files['store.elf']))
    ledger = Ledger(elf, extra=('blood_std',))
    require(elf['e_entry'] == START and [(s['p_vaddr'], s['p_filesz'], s['p_memsz'], s['p_flags'])
            for s in elf.iter_segments(type='PT_LOAD')] ==
            [(START, 3944, 3944, 5), (START+4096, 0, 49152, 4)], 'wrong load geometry')
    code = ledger.parts[START]
    table = elf.get_section_by_name('.symtab')
    func = functions(elf)
    require(set(func) == definitions(files['firstlight.ll'].decode())
            and definitions(files['entry.ll'].decode()) == {'esp_app_main'}
            and set(func)-{'esp_app_main'} <= definitions(files[SHARD].decode()), 'unknown IR origin')
    for name, section, offset, size, count in [('entry.o', '.text.start', 0, 50, 3),
                                               ('app.o', '.flash.text', 50, 3894, 21)]:
        obj = ELFFile(BytesIO(files[name]))
        require(obj['e_type'] == 'ET_REL' and obj['e_machine'] == 'EM_RISCV' and
                [s.name for s in obj.iter_sections() if s['sh_flags'] & 2 and s['sh_size']] == [section],
                'unexpected object section')
        data = bytearray(obj.get_section_by_name(section).data())
        rel = obj.get_section_by_name('.rela'+section)
        require(len(data) == size and rel.num_relocations() == count, 'wrong object extent')
        for row in rel.iter_relocations():
            symbol = obj.get_section(rel['sh_link']).get_symbol(row['r_info_sym']).name
            linked, = table.get_symbol_by_name(symbol)
            target, kind, at = linked['st_value'], row['r_info_type'], row['r_offset']
            pc = START+offset+at
            require(row['r_addend'] == 0, 'unexpected addend')
            if kind == 24:
                # Paired PCREL_LO12_I: use this probe's stack, not C6 app addresses.
                require(name == 'entry.o' and at == 4 and target == START and symbol == '.Lpcrel_hi0'
                        and data[4:8] == pack('<I', 0x10113), 'wrong stack low relocation')
                data[4:8] = pack('<I', 0x10113 | ((STACK-target) & 0xfff) << 20)
            else:
                require((kind == 23 and name == 'entry.o' and at == 0 and target == STACK) or
                        (kind == 19 and symbol in {'esp_app_main', 'memcpy', '__blood_trap_assertion_failed_id',
                          '__blood_trap_bounds_check_id', '__blood_trap_integer_overflow_id'}), 'unexpected target')
                relocate(data, at, pc, kind, symbol, target)
        require(data == code[offset:offset+size], 'linked bytes differ: '+name)
        if name == 'entry.o':
            ledger.assign(START, size, 'assembly')
        else:
            require(functions(obj) == {k: (a-START-offset, n, section) for k, (a, n, _) in func.items()},
                    'wrong function extent')
            for k, (addr, n, sec) in func.items():
                require(sec == '.text', 'wrong executable section')
                if k == 'esp_app_main':
                    kind = 'glue'
                elif k.startswith('blood$std.slice_eq_nonempty_'):
                    kind = 'blood_std'
                else:
                    require(k.startswith('blood$abstore_abstore.'), 'unrecognized symbol')
                    kind = 'blood_root'
                ledger.assign(addr, n, kind)
    require(digest(files['store.elf']) == PIN, 'wrong pinned probe')
    return ledger.finish()


def observed_abi(elf):
    """Cross-check both fastcc call shapes against the original reset-to-return test."""
    cpu = machine(elf)
    calls = []
    a0, a1 = rv.UC_RISCV_REG_A0, rv.UC_RISCV_REG_A1

    def sample(m, pc, size, _):
        nor, arg = m.reg_read(a0), m.reg_read(a1)
        require(nor == 0x104fd0 and m.reg_read(rv.UC_RISCV_REG_SP) == 0x1047b0, 'unexpected NOR base')
        left, = unpack_from('<Q', m.mem_read(nor, 8))
        if pc == 0x100270:
            expect = bytes(i % 256 for i in range(336)) if not calls else b'\xa5'*336
            require(m.mem_read(arg, 336) == expect, 'wrong input pointer')
        else:
            raw = m.mem_read(arg, 16)
            ptr, pad, length = unpack_from('<IIQ', raw)
            require(pad == 0 and length == 336 and 0x1047b0 <= ptr <= nor-336, 'bad slice layout')
        calls.append((pc, left))

    for addr in (0x100270, 0x100666):
        cpu.hook_add(uc.UC_HOOK_CODE, sample, None, addr, addr)
    cpu.emu_start(START, START+16, count=4000000, timeout=2000000)
    require(cpu.reg_read(rv.UC_RISCV_REG_PC) == START+16 and not cpu.reg_read(a0)
            and not cpu.query(uc.UC_QUERY_TIMEOUT) and calls == list(zip(
                [0x100270, 0x100666]*3, [65536, 61088, 4447, 0, 4448, 0], strict=True)),
            'incomplete caller trace')


def audit(folder):
    staged = {'package.blood': STORE/'package.blood', 'store.blood': STORE/'store.blood',
              'nor.blood': STORE/'store_tests.blood', 'main.blood': PROBE/'main.blood'}
    require({p.name: p.read_bytes() for p in (folder/'src').glob('*.blood')} ==
            {k: v.read_bytes() for k, v in staged.items()}, 'different staged Blood source')
    files = {k: (folder/k).read_bytes() for k in ARTIFACTS}
    replay(folder, files)
    ledger = sections(files)
    elf = ELFFile(BytesIO(files['store.elf']))
    exercise(elf)
    observed_abi(elf)
    inputs = [*staged.values(), PROBE/'entry.s', PROBE/'ram.ld',
              ROOT/'tests/store_rv32.py', ROOT/'tooling/build-firstlight.py']
    return {'scope': 'Unchanged RV32 RAM NOR probe; emulator supplies write permission to the stack.',
            'inputs': {str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in inputs},
            'sha256': {k: digest(v) for k, v in files.items()}, 'ledger': ledger}


def controls(folder):
    """Require a specific refusal, not just a mismatch against the final digest."""
    files = {k: (folder/k).read_bytes() for k in ARTIFACTS}
    image = ELFFile(BytesIO(files['store.elf']))
    text = image.get_section_by_name('.text')['sh_offset']
    flags = image['e_phoff'] + image['e_phentsize'] + 24  # second ELF32 p_flags
    start = ELFFile(BytesIO(files['entry.o'])).get_section_by_name('.text.start')['sh_offset']
    app = ELFFile(BytesIO(files['app.o'])).get_section_by_name('.flash.text')['sh_offset']
    cases = [
        ('store.elf', flags, 1, 'unsupported executable span'),
        ('store.elf', flags, 2, 'wrong load geometry'),
        ('store.elf', text+8, 1, 'linked bytes differ: entry.o'),
        ('store.elf', text+50, 1, 'linked bytes differ: app.o'),
        ('entry.o', start, 1, 'relocation opcode'),
        ('entry.o', start+4, 1, 'wrong stack low relocation'),
        ('app.o', app, 1, 'linked bytes differ: app.o'),
        ('entry.ll', files['entry.ll'].index(b'@esp_app_main(')+1, 1, 'unknown IR origin'),
    ]
    for name, offset, mask, reason in cases:
        bad = bytearray(files[name])
        bad[offset] ^= mask
        try:
            sections({**files, name: bytes(bad)})
        except ValueError as exc:
            require(str(exc) == reason, f'{name} rejected for wrong reason: {exc}')
        else:
            raise ValueError('accepted altered '+name)
    print(len(cases), 'altered ledger inputs refused at the expected checks')


def reproduce(tag, upstream):
    require(re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,31}', tag), 'invalid output tag')
    out = ROOT/'.local'
    a, b = (out/('store-cuts-'+tag+suffix) for suffix in 'ab')
    require(not any(p.exists() or p.is_symlink() for p in (a, b)), 'choose a fresh output tag')
    pin = RECORD.read_bytes()
    for folder in (a, b):
        folder.mkdir(parents=True)
        build(upstream, folder)
        report = audit(folder)
        require((json.dumps(report, indent=2, sort_keys=True)+'\n').encode() == pin,
                'not the reviewed source, artifacts and ledger')
    for name in ARTIFACTS:
        require((a/name).read_bytes() == (b/name).read_bytes(), 'inconsistent builds: '+name)
    print('Two builds match all seven artifacts and the published ledger:', report['ledger']['bytes'])
    controls(a)


if __name__ == '__main__':
    require(len(sys.argv) == 3, 'usage: store_ledger.py TAG BLOOD_ESP')
    reproduce(sys.argv[1], Path(sys.argv[2]).resolve(strict=True))
