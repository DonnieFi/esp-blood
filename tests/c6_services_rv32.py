"""Apply the existing packet and RAM NOR oracles to the new Blood-rooted ELFs."""
from contextlib import redirect_stdout
from io import StringIO

import store_rv32 as legacy
import unicorn as uc
from air_ledger import EXPECTED
from air_rv32 import AirImage, check
from airnet_rv32 import ANSWER, ASK, BOUND, Slot, answer, lease, request
from elftools.elf.elffile import ELFFile
from rom_wake import Cold
from store_cuts import Probe, trial
from unicorn import riscv_const as rv
from wake_reset import WAKE
from wake_rv32 import Synchronous

HOOKS = ["__blood_trap_"+reason+"_id" for reason in ("assertion_failed", "bounds_check", "integer_overflow")]


def symbols_of(elf):
    return {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}


class SourceWake(AirImage):
    """The caller verifies the new hashes. Keep the original fixture's CPU and ABI."""

    def __init__(self, elf):
        self.text, self.ro, stack = (s.data() for s in elf.iter_segments(type="PT_LOAD"))
        check(not stack, "unexpected initial stack")
        self.sym = symbols_of(elf)
        self.ports = {self.sym[k]: k for k in EXPECTED}
        check(len(self.ports) == len(EXPECTED) == 13, "frame ABI")
        self.poll, = (v for k, v in self.sym.items() if ".NetStack.poll_" in k)


def wake(rom, image):
    for fill in (0xa5, 0x5a):
        turns = [*lease(), Slot(21, request()), Slot(22, ASK)]
        live = Cold(rom, Synchronous(image, turns), WAKE, fill).observe().complete()
        check(live.attempts[3:] == [(3, answer(8), True), (4, ANSWER, True)] and
              live.reports[-1] == (4, 5, BOUND, 1) and live.sessions == [1]*5 and
              set(live.calls) == set(image.ports.values()) | {"poll"}, "Wake exchange")
        for fault in ("silent", "drop", 2):
            refused = Synchronous(image, turns, fail_at=1, fault=fault).run(fill, True, 2).complete()
            check(not refused.attempts and not refused.ingress and not refused.staged, "turn did not stop")
    print("Wake: two ROM boots, all 13 ABI calls, DHCP, UDP and ARP; six app refusals. No radio.", flush=True)


class SourceStore(Probe):
    """Bind the new link. Use allowance limits, not the old binary's PC breakpoints."""

    def __init__(self, elf, symbols):
        self.elf = elf
        self.entry = {}
        for op in ("save", "load"):
            self.entry[op], = (pc for name, pc in symbols.items() if name.startswith("blood$abstore_abstore."+op+"_"))
        self.done, self.top = symbols["done"], symbols["__stack_top"]
        check(self.entry == {"save": 0x10023e, "load": 0x100612}
              and self.top == 0x10e000 and self.done == 0x100008, "store ABI")


def verify_copy(elf, symbols):
    for n in (0, 336, 337):
        cpu = legacy.machine(elf)
        for name in HOOKS:
            check(cpu.mem_read(symbols[name], 2) == b'\0\0', 'expected RV32 unimp: ' + name)
        dst = symbols['stack'] + 16
        src = dst + 512
        sample = bytes(i % 256 for i in range(336))
        sentinels = b'\xa5' * 337
        cpu.mem_write(dst, sentinels)
        cpu.mem_write(src, sample)
        stop = symbols['done']
        fault = symbols['__blood_trap_assertion_failed_id']
        cpu.reg_write(rv.UC_RISCV_REG_SP, symbols['__stack_top'])
        cpu.reg_write(rv.UC_RISCV_REG_RA, stop)
        cpu.reg_write(rv.UC_RISCV_REG_A0, dst)
        cpu.reg_write(rv.UC_RISCV_REG_A1, src if n == 336 else 0)
        cpu.reg_write(rv.UC_RISCV_REG_A2, n)
        end = fault if n == 337 else stop
        cpu.emu_start(symbols['memcpy'], end, count=15000)
        check(cpu.reg_read(rv.UC_RISCV_REG_PC) == end, f'wrong copy stop for {n}')
        if n == 337:
            try:
                cpu.emu_start(fault, stop, count=1)
            except uc.UcError as err:
                check(err.errno in (uc.UC_ERR_EXCEPTION, uc.UC_ERR_INSN_INVALID), f'unexpected fault: {err}')
            else:
                raise AssertionError('oversize copy trap did not fault')
        else:
            check(cpu.reg_read(rv.UC_RISCV_REG_A0) == dst, 'copy did not return original dst')
        expected = sample + sentinels[-1:] if n == 336 else sentinels
        check(cpu.mem_read(dst, 337) == expected, f'unexpected destination for copy length {n}')


def store(elf):
    # Reuse the snapshot checks, not the old object's printed link inventory.
    with redirect_stdout(StringIO()):
        legacy.exercise(elf)
    symbols = symbols_of(elf)
    verify_copy(elf, symbols)
    probe = SourceStore(elf, symbols)
    for target in (0, 1):
        for wrap in (0, 1):
            for cut in (0, 1, 7, 351, 352, 4095, 4096, 4097, 4335, 4336, 4337,
                        4431, 4432, 4433, 4443, 4444, 4445, 4446, 4447, 4448):
                trial(probe, target, wrap, cut, 0xa5)
    print("Store: save, torn commit, recovery, retry; copy lengths 0/336/337; 80 RAM NOR budgets.", flush=True)


def services(rom, files):
    with files["store"].open("rb") as stream:
        store(ELFFile(stream))
    with files["wake"].open("rb") as stream:
        wake(rom, SourceWake(ELFFile(stream)))
