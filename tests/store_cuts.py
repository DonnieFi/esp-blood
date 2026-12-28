"""Power-cut model for the pinned store probe. RAM only, no flash or ROM access."""
import gc
import json
import struct
import sys
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from store_rv32 import SLOT, ELFFile, check, machine, rv, slot, uc

PIN = "19807254e8543c26aa0031fdfab7d3f2cc454e7e10b5c4e020daaabaf23291be"
SECTOR, SIZE = 4096, 336
SPAN = SECTOR+SIZE+16
DEVICE, BUFFER = 0x121000, 0x131000
NOR, SLICE = DEVICE-8, BUFFER-16
A0, A1, SP = rv.UC_RISCV_REG_A0, rv.UC_RISCV_REG_A1, rv.UC_RISCV_REG_SP
PC, RA = rv.UC_RISCV_REG_PC, rv.UC_RISCV_REG_RA
RW = uc.UC_PROT_READ | uc.UC_PROT_WRITE


class Probe:
    def __init__(self, path):
        data = Path(path).read_bytes()
        check(sha256(data).hexdigest() == PIN, "unrecognized store ELF")
        self.elf = ELFFile(BytesIO(data))
        symbols = {s.name: s['st_value'] for s in self.elf.get_section_by_name('.symtab').iter_symbols()}
        self.entry = {}
        for op in ('save', 'load'):
            self.entry[op], = (pc for name, pc in symbols.items()
                               if name.startswith('blood$abstore_abstore.'+op+'_'))
        self.done, self.top = symbols['done'], symbols['__stack_top']
        check(self.entry == {'save': 0x100270, 'load': 0x100666}
              and self.top == 0x10d000 and self.done == 0x100010, "store ABI drift")

    def call(self, raw, src=None, *, budget=SPAN, fill=0xa5, trace=None, stop=None):
        # fastcc, specialized save(ptr Nor, ptr bytes); load(ptr Nor, ptr slice).
        # Only the image crosses calls; no stack, CPU register or budget survives.
        op = 'load' if src is None else 'save'
        check(len(raw) == SLOT*2 and 0 <= budget <= SPAN and (src is None or len(src) == SIZE),
              "bad call")
        m = machine(self.elf)
        m.mem_write(self.top-49152, bytes([fill])*49152)
        m.mem_map(DEVICE-SECTOR, SECTOR+SLOT*2, RW)
        m.mem_write(NOR, struct.pack('<Q', budget)+raw)
        m.mem_map(BUFFER-SECTOR, SECTOR*2, RW)
        m.mem_write(SLICE, struct.pack('<IIQ', BUFFER, 0, SIZE))
        m.mem_protect(BUFFER-SECTOR, SECTOR, uc.UC_PROT_READ)
        if src is None:
            m.mem_protect(DEVICE-SECTOR, SECTOR+SLOT*2, uc.UC_PROT_READ)
            m.mem_write(BUFFER, bytes([fill])*SECTOR)
            output = bytearray()

            def copied(cpu, kind, addr, n, value, _):
                check(n == 1 and addr == BUFFER+len(output), "unexpected load output store")
                output.append(value)
            m.hook_add(uc.UC_HOOK_MEM_WRITE, copied, None, BUFFER, BUFFER+SECTOR-1)
        else:
            m.mem_write(BUFFER, src)
            m.mem_protect(BUFFER, SECTOR, uc.UC_PROT_READ)
        if stop is not None:
            check(src is not None and 0 <= stop <= SPAN and budget == SPAN
                  and trace == [], "invalid CPU cutoff")
            # Break *before* the next SB or just after committing the last byte.
            # The mock still has a full allowance; this is not its failure return.
            pc = 0x100ce8 if stop < SECTOR else 0x100f0e if stop < SPAN else 0x100f12

            def cut(cpu, address, size, _):
                if len(trace) == stop:
                    cpu.emu_stop()
            m.hook_add(uc.UC_HOOK_CODE, cut, None, pc, pc)
        if trace is not None:
            def write(cpu, kind, addr, n, value, _):
                check(kind == uc.UC_MEM_WRITE and n == 1, "unexpected flash width")
                trace.append((addr-DEVICE, value))
            m.hook_add(uc.UC_HOOK_MEM_WRITE, write, None, DEVICE, DEVICE+2*SLOT-1)
        for reg, val in ((SP, self.top), (RA, self.done), (A0, NOR), (A1, SLICE if src is None else BUFFER)):
            m.reg_write(reg, val)
        m.emu_start(self.entry[op], self.done, count=2000000, timeout=2000000)
        check(not any(m.mem_read(DEVICE-SECTOR, SECTOR-8)), "write below NOR")
        if stop is not None:
            check(m.reg_read(PC) == pc and len(trace) == stop and not m.query(uc.UC_QUERY_TIMEOUT),
                  "wrong CPU cutoff")
            return None, bytes(m.mem_read(DEVICE, SLOT*2)), None
        check(m.reg_read(PC) == self.done and not m.query(uc.UC_QUERY_TIMEOUT)
              and m.reg_read(SP) == self.top, "wrong return or timeout")
        rc, = struct.unpack('<i', struct.pack('<I', m.reg_read(A0)))
        left, = struct.unpack('<Q', m.mem_read(NOR, 8))
        check(left == (budget if src is None else 0), "unexpected NOR budget")
        after = bytes(m.mem_read(DEVICE, SLOT*2))
        buf = bytes(m.mem_read(BUFFER, SECTOR))
        if src is None:
            check(output == buf[:SIZE], "partial load or output mismatch")
            check(buf[SIZE:] == bytes([fill])*(SECTOR-SIZE), "load overrun")
        else:
            check(buf == src+bytes(SECTOR-SIZE), "source changed")
        return rc, after, buf[:SIZE]


def scenario(target, wrap):
    """Use distinct record contents and non-erased tails to expose collateral stores."""
    prior = 0xfffffffe if wrap else 23
    successor = 1 if wrap else 24
    old = bytes((i*71+11) & 255 for i in range(SIZE))
    fresh = b'\xa5'*(SIZE-1)+b'\x1a'  # Final payload CRC byte is already FF.
    record = slot(successor, fresh)
    check(record[12:16] == bytes.fromhex('f233bbff'), "CRC fixture changed")
    roles = [slot(prior, old), slot(prior, old)]
    roles[target] = slot(prior-1, bytes(range(168))*2)
    raw = b''.join(buf[:SIZE+16]+bytes([0x5c+i])*(SLOT-SIZE-16) for i, buf in enumerate(roles))
    start = target*SLOT
    # Independent physical schedule: erase, payload, sequence/length/CRC, magic.
    writes = [(start+i, 255) for i in range(SECTOR)]
    for lo, hi in ((16, SIZE+16), (4, 16), (0, 4)):
        writes.extend((start+i, record[i]) for i in range(lo, hi))
    check(len(writes) == SPAN, "schedule length")
    final = raw[:start]+record[:SECTOR]+raw[start+SECTOR:]
    return raw, old, fresh, writes, final


def trial(probe, target, wrap, cut, fill, *, stop=False):
    check(target in (0, 1) and wrap in (0, 1) and 0 <= cut <= SPAN and
          0 <= fill < 256 and stop in (0, 1), "invalid trial")
    raw, old, fresh, writes, final = scenario(target, wrap)
    expected = bytearray(raw)
    for at, byte in writes[:cut]:
        expected[at] = byte
    trace = []
    if stop:
        rc, after, _ = probe.call(raw, fresh, stop=cut, trace=trace, fill=fill)
        check(rc is None, "cut returned")
    else:
        rc, after, _ = probe.call(raw, fresh, budget=cut, trace=trace, fill=fill)
        want = -4 if cut < SECTOR else -5 if cut < SECTOR+SIZE else -6 if cut < SPAN else 0
        check(rc == want, f"wrong failure stage: {rc}, expected {want}")
    check(trace == writes[:cut], "unexpected erase or program order")
    check(after == expected, "wrong prefix or collateral change")

    def recover(image, want, poison):
        code, identical, got = probe.call(image, fill=poison)
        check(code == SIZE and identical == image and got == want, "wrong fresh-CPU load")

    recover(after, fresh if cut == SPAN else old, fill ^ 0xff)
    if cut < SPAN:
        retry = []
        code, committed, _ = probe.call(after, fresh, fill=fill ^ 0x33, trace=retry)
        check(code == 0 and committed == final and retry == writes, "retry failed")
        recover(committed, fresh, fill ^ 0xcc)


def boundaries(probe):
    cases = (0, 1, 7, 351, 352, 4095, 4096, 4097, 4335, 4336, 4337,
             4431, 4432, 4433, 4443, 4444, 4445, 4446, 4447, 4448)
    for target in (0, 1):
        for wrap in (0, 1):
            for cut in cases:
                for stop in (False, True):
                    trial(probe, target, wrap, cut, 0x5a if stop else 0xa5, stop=stop)
            gc.collect()
    print("160 stage-boundary trials: ordered writes, fresh loads and retries")


def sweep(probe):
    check(SPAN == 4448 and SIZE == 336, "unexpected record extent")
    for target in (0, 1):
        count = halted = 0
        for cut in range(SPAN+1):
            trial(probe, target, target, cut, (cut*37+target) & 255)
            count += 1
            trial(probe, target, 1-target, cut, (cut*53+1) & 255, stop=True)
            halted += 1
            if count % 64 == 0:
                gc.collect()
            if count % 1024 == 0:
                print("slot", target, "completed prefixes", count, flush=True)
        check((count, halted) == (4449, 4449), "incomplete sweep")
        print("slot", target, "budget cases", count, "CPU cuts", halted, flush=True)


def stream(probe):
    for n, line in enumerate(sys.stdin, 1):
        args = json.loads(line)
        try:
            target, wrap, cut, fill, stop = args
            trial(probe, target, wrap, cut, fill, stop=stop)
            error = None
        except AssertionError as exc:
            error = str(exc)
        print(json.dumps([args, error]), flush=True)
        if n % 16 == 0:
            gc.collect()


if __name__ == '__main__':
    image = Probe(sys.argv[1])
    if sys.argv[2:] == ['--sweep']:
        sweep(image)
    elif sys.argv[2:] == ['--stream']:
        stream(image)
    else:
        check(not sys.argv[2:], "invalid mode")
        boundaries(image)
