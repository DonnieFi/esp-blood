"""One fixed C6 diagnostic transcript. No serial port, stub, device or image file."""
from collections import deque
from functools import reduce
from hashlib import sha256
from operator import xor
from pathlib import Path
from struct import pack
import sys

from esptool.loader import ESPLoader
from esptool.targets.esp32c6 import ESP32C6ROM

from beacon_rv32 import PACKETS, SHA
from direct_capsule import load
from firstlight_rv32 import SRAM, Rejected, check

BANNER = (b"ESP-ROM:esp32c6-20220919\r\n", b"Build:Sep 19 2022\r\n",
          b"rst:0x1 (POWERON),boot:0x4 (DOWNLOAD(USB/UART0/SDIO_FEI_FEO))\r\n",
          b"waiting for download\r\n")
REPLIES = (BANNER + (bytes.fromhex("c0010804000707122000000000c0"),)*8
           + tuple(b"\xc0\x01"+bytes([op, 4])+bytes(9)+b"\xc0" for op in (5, 7, 6)))
ENDS = (46, 72, 884, 902)
ADVANCE = {4: 0, 12: 1, 13: 2, 14: 3}


class Capture:
    """Only esptool's request encoder. No loader construction or port opening."""
    IS_STUB = False
    ESP_CMDS = ESP32C6ROM.ESP_CMDS
    checksum = staticmethod(ESPLoader.checksum)
    write = ESPLoader.write

    def __init__(self):
        from io import BytesIO
        self._port = BytesIO()
        self._port.timeout = 1
        self.frames = []

    def trace(self, *args, **kwargs):
        pass

    def check_command(self, name, op, data, chk=0, **kwargs):
        before = self._port.tell()
        ESPLoader.command(self, op, data, chk, wait_response=False)
        self.frames.append(self._port.getvalue()[before:])


def inspect(frames, data):
    """Compare fixed application, lengths, sequence, checksum and exact SLIP bytes."""
    check(len(data) == 784 and sha256(data).hexdigest() ==
          "5aca085d434a4b4ca7d2b080d24806d7fb813f1169312a7fcfc0ca11abfa7ff6", "payload")
    check(tuple(map(len, frames)) == (46, 26, 812, 18), "frame lengths")
    expected = (b"\x07\x07\x12\x20"+32*b"\x55", pack("<4I", 784, 1, 6144, SRAM),
                pack("<4I", 784, 0, 0, 0)+data, pack("<II", 0, SRAM))
    for wire, op, content in zip(frames, (8, 5, 7, 6), expected, strict=True):
        checksum = reduce(xor, data, 0xef) if op == 7 else 0
        packet = pack("<BBHI", 0, op, len(content), checksum)+content
        escaped = packet.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc")
        check(wire == b"\xc0"+escaped+b"\xc0", "request bytes")
    check(sha256(b"".join(frames)).hexdigest() ==
          "48ed6c9306a0009e5349eaf021dfcd19f944ec31140b3ef2017ce6ec6e8546c1", "transcript")


class Plan:
    def __init__(self, elf):
        self.app, image, text = load(elf, SHA)
        self.data = self.app.loads[0][3]
        check(len(image) == 864 and len(text) == 782 and self.data == text+b"\0\0", "wrong beacon")
        tool = Capture()
        tool.check_command("sync", tool.ESP_CMDS["SYNC"], b"\x07\x07\x12\x20"+32*b"\x55")
        ESPLoader.mem_begin(tool, len(self.data), 1, ESP32C6ROM.ESP_RAM_BLOCK, self.app.entry)
        ESPLoader.mem_block(tool, self.data, 0)
        ESPLoader.mem_finish(tool, self.app.entry)
        self.requests = tuple(tool.frames)
        inspect(self.requests, self.data)


class Peer:
    """A scripted host. Only a dequeued packet advances this peer, never a strobe."""
    def __init__(self, plan, limit=902, *, flag=0):
        check(0 <= limit <= ENDS[-1] and flag in (0, 1), "input profile")
        self.plan, self.limit, self.flag = plan, limit, flag
        self.consumed, self.chunks = [], []
        self.incoming, self.chunk = deque(), deque()
        self.stream = b"".join(plan.requests)
        self.used = 0
        self.marker = None

    def receive(self, packet):
        i = len(self.consumed)
        check(not self.incoming and not self.chunk and i < len(REPLIES)
              and packet == REPLIES[i], "unexpected ROM packet")
        required = 0 if i < 4 else ENDS[0 if i < 12 else i-11]
        check(self.used == required, "reply without complete request")
        self.consumed.append(packet)
        if i+1 in ADVANCE:
            frame = self.plan.requests[ADVANCE[i+1]][:self.limit-self.used]
            self.incoming.extend(frame[j:j+64] for j in range(0, len(frame), 64))

    def available(self):
        if not self.chunk and self.incoming:
            part = self.incoming.popleft()
            self.chunks.append(len(part))
            self.chunk.extend(part)
        return bool(self.chunk)

    def octet(self):
        check(self.chunk, "read without data")
        octet = self.chunk.popleft()
        check(self.used < self.limit and octet == self.stream[self.used], "wrong queued byte")
        self.used += 1
        return octet

    def receipt(self, packet):
        check(self.used == self.limit == ENDS[-1] and tuple(self.consumed) == REPLIES
              and not self.available() and self.marker is None and packet == PACKETS[self.flag],
              "unexpected application packet")
        self.marker = packet


def exercise(plan):
    def reject(fn):
        try:
            fn()
        except Rejected:
            return
        raise AssertionError("control was accepted")

    for i, frame in enumerate(plan.requests):
        for j in range(len(frame)):
            bad = list(plan.requests)
            bad[i] = frame[:j]+bytes([frame[j] ^ (1 << (j % 8))])+frame[j+1:]
            reject(lambda: inspect(bad, plan.data))
    for i in range(4):
        reject(lambda: inspect(plan.requests[:i], plan.data))
    for flag in (0, 1):
        peer = Peer(plan, flag=flag)
        for packet in REPLIES:
            reject(lambda: peer.receipt(PACKETS[flag]))
            reject(lambda: peer.receive(packet[:-1]))
            wrong = REPLIES[-1] if packet != REPLIES[-1] else REPLIES[0]
            reject(lambda: peer.receive(wrong))
            before = len(peer.consumed)
            peer.receive(packet)
            check(len(peer.consumed) == before+1, "duplicate reply")
            if peer.available():
                reject(lambda: peer.receive(REPLIES[len(peer.consumed)]))
                data = bytearray()
                while peer.available():
                    data.append(peer.octet())
                check(data == plan.requests[ADVANCE[len(peer.consumed)]], "wrong request delivered")
        check(peer.marker is None and peer.chunks == [46, 26]+[64]*12+[44, 18], "premature receipt")
        for packet in (b"", PACKETS[flag][:-1], REPLIES[-1], PACKETS[1-flag], PACKETS[flag]*2):
            reject(lambda: peer.receipt(packet))
        peer.receipt(PACKETS[flag])
        reject(lambda: peer.receipt(PACKETS[flag]))
    broken = Peer(plan)
    for packet in BANNER:
        broken.receive(packet)
    check(broken.available(), "no queued bytes")
    broken.chunk[0] ^= 1
    reject(broken.octet)
    for limit in (0, 45, 71, 883, 901):
        short = Peer(plan, limit)
        for packet in REPLIES:
            if short.used == limit and len(short.consumed) in ADVANCE:
                reject(lambda: short.receive(packet))
                break
            short.receive(packet)
            while short.available():
                short.octet()
        else:
            raise AssertionError("truncated transcript reached the end")
    print("Fixed 902-byte request stream, 16 chunks, 15 ROM packets; host-only controls passed")


if __name__ == "__main__":
    exercise(Plan(Path(sys.argv[1])))
