"""Verify and exercise the linked cooperative frame ABI. No network or devices."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys

from elftools.elf.elffile import ELFFile
import unicorn as uc
from unicorn import riscv_const as rv

from frame_rv32 import BASE, RO, STACK, TOP, MAX, check

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tooling"))
import air_ledger as audit  # noqa: E402

USABLE, END = STACK + 4096, TOP + 0x6000
STATUS, HEAD, COUNT, RECEIVED, DROPS, SENT = range(TOP + 4, TOP + 28, 4)
RELEASED, PENDING, TX_LEN, AP_COUNT, TX_ERROR = range(TOP + 36, TOP + 56, 4)
MAC, LENGTH, RX, TX = TOP + 64, TOP + 128, TOP + 4096, TOP + 0x5800
ARGS = (rv.UC_RISCV_REG_A0, rv.UC_RISCV_REG_A1, rv.UC_RISCV_REG_A2)
SAVED = (rv.UC_RISCV_REG_GP, rv.UC_RISCV_REG_TP, rv.UC_RISCV_REG_SP,
         *(getattr(rv, "UC_RISCV_REG_S" + str(i)) for i in range(12)))
PC, SP = rv.UC_RISCV_REG_PC, rv.UC_RISCV_REG_SP


def word(m, addr):
    return int.from_bytes(m.mem_read(addr, 4), "little")


class AirImage:
    def __init__(self, out, pin="air"):
        doc = ROOT / "docs/firstlight" / (pin + ".json")
        check(doc.read_bytes() == (out / "provenance.json").read_bytes(), "proof drift")
        proof = json.loads(doc.read_text())
        for parent, key in [(ROOT, "inputs"), (out, "sha256")]:
            for path, digest in proof[key].items():
                check(sha256((parent / path).read_bytes()).hexdigest() == digest, "drift: " + path)
        audit.relink(out)
        check(audit.inspect(out) == proof["ledger"], "ledger mismatch")
        raw = (out / "air.elf").read_bytes()
        elf = ELFFile(BytesIO(raw))
        check(elf.elfclass == 32 and elf.little_endian and elf["e_machine"] == "EM_RISCV", "target")
        self.text, self.ro, stack = [s.data() for s in elf.iter_segments(type="PT_LOAD")]
        check(not stack, "initialized stack")
        self.sym = {s.name: s["st_value"] for s in elf.get_section_by_name(".symtab").iter_symbols()}
        self.ports = {self.sym[k]: k for k in audit.EXPECTED}
        check(len(self.ports) == len(audit.EXPECTED), "aliased frame ABI")

    def cpu(self, dirty):
        m = uc.Uc(uc.UC_ARCH_RISCV, uc.UC_MODE_RISCV32)
        for addr, data, flags in [(BASE, self.text, uc.UC_PROT_READ | uc.UC_PROT_EXEC),
                                  (RO, self.ro, uc.UC_PROT_READ),
                                  (USABLE, bytes([dirty]) * (END-USABLE), uc.UC_PROT_READ | uc.UC_PROT_WRITE)]:
            m.mem_map(addr, (len(data)+4095) & ~4095, flags)
            m.mem_write(addr, data)
        m.reg_write(SP, 0xffff0000)
        m.reg_write(rv.UC_RISCV_REG_MSTATUS, 8)
        m.reg_write(rv.UC_RISCV_REG_MIE, 0x888)
        m.reg_write(rv.UC_RISCV_REG_MTVEC, 0x1001)
        return m


def ready(m, image):
    check(m.reg_read(SP) == TOP and m.reg_read(rv.UC_RISCV_REG_MTVEC) == image.sym["trap"]
          and m.reg_read(rv.UC_RISCV_REG_MIE) == 0 and not m.reg_read(rv.UC_RISCV_REG_MSTATUS) & 8,
          "startup contract")


def smoke(image, dirty):
    m = image.cpu(dirty)
    cursor, order = USABLE, []
    frame = bytes([2, 0, 0, 0, 0, 11]) + bytes(57) + b"*"

    def memory(m, access, addr, size, value, unused):
        nonlocal cursor
        if cursor < END:
            check((addr, size, access, value, m.reg_read(PC)) == (cursor, 4, uc.UC_MEM_WRITE, 0, BASE+46),
                  "storage must be cleared before use")
            cursor += 4
        elif TOP <= addr < END:
            op = ("read" if access == uc.UC_MEM_READ else "write") + str(8*size)
            check(size in (1, 4) and addr+size <= END and not addr % size and
                  m.reg_read(PC) == image.sym[("rv_" if size == 1 else "esp_mmio_") + op], "port access")
        elif RO <= addr < RO+len(image.ro):
            check(access == uc.UC_MEM_READ and addr+size <= RO+len(image.ro), "read-only data")
        else:
            check(USABLE <= addr and addr+size <= TOP, "stack bounds")

    def entered(m, pc, size, name):
        sp = m.reg_read(SP)
        check(cursor == END and USABLE <= sp <= TOP and sp % 16 == 0, "ABI entry")
        args = [m.reg_read(r) for r in ARGS]
        order.append(name)
        if name in ("wifi_rt_get_mac", "lab_ingress", "wifi_rt_poll_rx", "wifi_rt_send_tx"):
            length = 6 if name == "wifi_rt_get_mac" else args[1]
            check(length in (6, 64) and sp <= args[0] <= TOP-length, "caller pointer")
        if name == "wifi_rt_poll_rx":
            check(m.mem_read(args[0]+63, 1) == b"c" and m.mem_read(RX, 64) == frame and
                  word(m, RELEASED) == 1 and word(m, COUNT) == 1, "independent RX copy")
        if name == "lab_complete":
            index = order.count(name) - 1
            check(args[0] == (2, 1, 1)[index] and word(m, PENDING) == int(index != 2) and
                  word(m, TX_LEN) == (64 if index != 2 else 0) and m.mem_read(TX, 64) == frame,
                  "completion ownership")

    m.hook_add(uc.UC_HOOK_MEM_READ | uc.UC_HOOK_MEM_WRITE, memory)
    for pc, name in image.ports.items():
        m.hook_add(uc.UC_HOOK_CODE, entered, name, pc, pc)
    m.emu_start(BASE, image.sym["park"], count=1_000_000, timeout=4_000_000)
    ready(m, image)
    check(m.reg_read(PC) == image.sym["park"] and m.reg_read(ARGS[0]) == 0, "Blood caller")
    check(len(order) == 22 and set(order) == set(image.ports.values()), "call coverage")
    check([word(m, a) for a in (TOP, STATUS, HEAD, COUNT, RECEIVED, DROPS, SENT, PENDING, TX_LEN)]
          == [1, 2, 1, 0, 1, 0, 1, 0, 0], "final state")
    return order


class Caller:
    """Independent ILP32 caller. The extra page is a lab buffer, not an ELF segment."""
    def __init__(self, image, dirty=0xa5, caller_bytes=0):
        self.image, self.m = image, image.cpu(dirty)
        m = self.m
        m.emu_start(BASE, image.sym["esp_app_main"], count=250_000, timeout=2_000_000)
        ready(m, image)
        check(m.reg_read(PC) == image.sym["esp_app_main"] and not any(m.mem_read(USABLE, END-USABLE)),
              "cold storage")
        check(0 <= caller_bytes <= 4096 and not caller_bytes % 16, "caller reservation")
        m.reg_write(SP, TOP-caller_bytes)
        m.mem_map(END, 4096, uc.UC_PROT_READ | uc.UC_PROT_WRITE)
        m.mem_write(END, bytes([dirty])*4096)
        for i, reg in enumerate(SAVED):
            if reg != SP:
                m.reg_write(reg, 0x3154fedc ^ (i * 0x01010101))
        self.saved = [m.reg_read(r) for r in SAVED]

    def __call__(self, name, *args):
        result, types = audit.EXPECTED[name]
        check(len(args) == len(types) and all(0 <= a <= 0xffffffff for a in args), "ILP32 call")
        m, sym = self.m, self.image.sym
        for r, value in zip(ARGS, args):
            m.reg_write(r, value)
        m.reg_write(rv.UC_RISCV_REG_RA, sym["park"])
        m.emu_start(sym[name], sym["park"], count=200_000)
        check(m.reg_read(PC) == sym["park"] and self.saved == [m.reg_read(r) for r in SAVED],
              "callee-saved registers or return")
        if result == "i64":
            return m.reg_read(ARGS[0]) | (m.reg_read(ARGS[1]) << 32)
        if result == "i32":
            return m.reg_read(ARGS[0])


def direct(image):
    c = Caller(image)
    src = END + 4096 - MAX
    payload = bytes(range(256))*6
    c.m.mem_write(src, payload)
    check(c("lab_begin", 2) == 0 and c("lab_begin", 1) == 1, "mode")
    check(c("lab_tick", 7, 1) == 1 and c("wifi_rt_now_ms") == 0x100000007, "64-bit time")
    check(c("lab_tick", 8, 0) == 0 and c("wifi_rt_now_ms") == 0x100000007, "backwards")
    c("wifi_rt_on_event", 4, 0xffffffff, 0xffffffff)
    for addr in (0, src+1, TOP, END-1, 0xffffffff):
        check(c("wifi_rt_send_tx", addr, MAX) == 0, "TX bounds")
    check(c("wifi_rt_send_tx", src, MAX) == 1, "full TX")
    c.m.mem_write(src, bytes(MAX))
    check(c("lab_begin", 1) == 0 and c("wifi_rt_send_tx", src, 14) == 0
          and c("lab_complete", 2) == 0, "busy or reset")
    c("wifi_rt_on_event", 5, 0, 0)
    check(c.m.mem_read(TX, MAX) == payload and word(c.m, TX_LEN) == MAX and
          c("wifi_rt_tx_count") == 1 and c("lab_complete", 1) == 1 and c("lab_complete", 1) == 0,
          "TX released more than once")
    c("wifi_rt_on_event", 4, 0, 0)
    check(c("wifi_rt_send_tx", src, 14) == 1 and c("lab_complete", 1) == 0
          and c("lab_complete", 2) == 1, "completion replay")
    c.m.mem_write(src, payload)
    check(c("lab_ingress", src+1, MAX, 1) == 0 and c("wifi_rt_rx_count") == 0 and word(c.m, RELEASED) == 1,
          "invalid RX")
    check(c("lab_ingress", src, MAX, 1) == 0x102 and c("lab_ingress", src, MAX, 2) == 0,
          "ticket replay or maximum RX")
    c.m.mem_write(src, bytes([0x93])*MAX)
    check(c("wifi_rt_poll_rx", src+1, MAX) == 0 and c("wifi_rt_poll_rx", src, MAX) == MAX
          and c.m.mem_read(src, MAX) == payload,
          "invalid destination must leave frame queued")


if __name__ == "__main__":
    sample = AirImage(Path(sys.argv[1]))
    check(smoke(sample, 0xa5) == smoke(sample, 0x5a), "initial RAM influenced call order")
    direct(sample)
    print("air: two cold starts x 37,888 zero stores, 22 calls each, 13 ABI entries; ILP32 controls passed")
