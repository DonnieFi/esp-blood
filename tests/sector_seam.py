"""Blue Eyes C6 sector model. Synthetic memory only; no hardware or capture inputs."""
import argparse
import json
import os
import resource
import stat
import sys
from hashlib import sha256
from pathlib import Path

from app_frame import LIMIT, SLOT, built
from firstlight_rv32 import Rejected, check
from rom_witness import FRAME, SHA
from sdk_handoff import TABLE_HASH
from sdk_load import SDK_BIN, SDK_ELF

SIZE, BLOCK, FRAME_BYTES = 4 << 20, 4096, 65648
SPAN = (FRAME_BYTES + BLOCK-1) // BLOCK * BLOCK
STOP = SLOT + SPAN
NATIVE_BYTES = 790368
NATIVE_SHA = "0b1d2553d981179a46b5d53c9dfcc9a6eb1e684e84a1937abc0fa045756fafe5"
BLANK = b"\xff" * BLOCK
OFFSETS = range(0, SPAN, BLOCK)


def build_file(path, length, digest):
    # Reject a device, link, FIFO or full-device capture before reading it.
    fd = os.open(path, os.O_PATH | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        check(stat.S_ISREG(info.st_mode) and info.st_size == length, "expected regular build file")
        with open(f"/proc/self/fd/{fd}", "rb") as source:
            data = source.read(length + 1)
        after = os.fstat(fd)
        check(after.st_size == info.st_size and after.st_mtime_ns == info.st_mtime_ns
              and after.st_ctime_ns == info.st_ctime_ns and len(data) == length
              and sha256(data).hexdigest() == digest, "unrecognized build input")
        return data
    finally:
        os.close(fd)


def fixtures(sdk, elf, native):
    app = build_file(native, NATIVE_BYTES, NATIVE_SHA)
    loader = build_file(sdk / "bootloader/bootloader.bin", 22064, SDK_BIN)
    table = build_file(sdk / "partition_table/partition-table.bin", 3072, TABLE_HASH)
    build_file(sdk / "bootloader/bootloader.elf", 562692, SDK_ELF)
    build_file(elf, 9440, SHA)
    _, frame, text = built(elf, SHA)
    check(len(frame) == FRAME_BYTES and sha256(frame).hexdigest() == FRAME, "wrong witness frame")
    check(SPAN == 17 * BLOCK and STOP == 0x21000 and STOP < SLOT + len(app) < LIMIT,
          "unexpected sector geometry")
    check(all(b != 255 for b in app[FRAME_BYTES:SPAN]), "expected non-erased native10 seam")
    check(sha256(app[:-32]).digest() == app[-32:], "native10 image digest")
    # Nonblank canaries outside the build products, never settings or pairing data.
    area = bytearray(bytes(range(256)) * (SIZE // 256))
    area[:len(loader)] = loader
    area[0x8000:0x8000+len(table)] = table
    area[SLOT:SLOT+len(app)] = app
    saved = bytes(area)
    area[SLOT:SLOT+len(frame)] = frame
    return saved, bytes(area), text


def region(saved, observed):
    """Reject, do not attempt to repair, any change outside the overlap."""
    check(len(observed) == len(saved) == SIZE and saved[:SLOT] == observed[:SLOT]
          and saved[STOP:] == observed[STOP:], "outside the 17 sectors")
    return bytearray(observed[SLOT:STOP])


def retry(work, target):
    # Idempotent retry. Only rewrite differing sectors. Neither argument
    # contains any bytes outside the modeled window.
    check(len(work) == len(target) == SPAN, "wrong recovery extent")
    count = 0
    for off in OFFSETS:
        end = off + BLOCK
        if work[off:end] != target[off:end]:
            work[off:end] = BLANK
            work[off:end] = target[off:end]
            count += 1
    return count


def checked_retry(saved, observed):
    work = region(saved, observed)
    goal = saved[SLOT:STOP]
    retry(work, goal)
    check(retry(work, goal) == 0, "retry changed a recovered sector")
    recovered = observed[:SLOT] + work + observed[STOP:]
    check(recovered == saved, "incomplete full-media comparison")
    return recovered


def sweep(start, end, visible, baseline):
    """One sequential sector model. Check every byte prefix after each erase."""
    work = bytearray(start)
    trials = ready = false_ready = 0
    for off in OFFSETS:
        top = off + BLOCK
        work[off:top] = BLANK
        for n in range(BLOCK + 1):
            cut = off + n
            if n:
                work[cut-1] = end[cut-1]
            check(work[:cut] == end[:cut] and work[cut:top] == BLANK[n:]
                  and work[top:] == start[top:], "wrong partial sector")
            full = work == end
            check(full == (cut == SPAN), "unexpected full match")
            app_only = work[:visible] == end[:visible]
            if app_only and not full:
                check(visible == FRAME_BYTES and FRAME_BYTES <= cut < SPAN, "spurious image match")
                false_ready += 1
            restored = work.copy()
            retry(restored, baseline)
            check(restored == baseline, "interrupted recovery")
            ready += full
            trials += 1
    check(ready == 1 and work == end and trials == 69649, "missing sector cut")
    return trials, false_ready


def cut(work, target, index, n):
    """Apply a cut after n target bytes of sector index, with erased remainder."""
    check(len(work) == len(target) == SPAN and 0 <= index < len(OFFSETS)
          and 0 <= n <= BLOCK, "cut bounds")
    at = index * BLOCK
    work[:at] = target[:at]
    work[at:at+BLOCK] = BLANK
    work[at:at+n] = target[at:at+n]


def nested(start, goal, i, n, j, k):
    work = bytearray(start)
    cut(work, goal, i, n)
    cut(work, start, j, k)
    # Independent per-sector oracle. A return interruption may extend
    # past the first interrupted write; model the entire visited span.
    for s, off in enumerate(OFFSETS):
        old, new = start[off:off+BLOCK], goal[off:off+BLOCK]
        if s < j:
            expected = old
        elif s == j:
            expected = old[:k] + BLANK[k:]
        elif s < i:
            expected = new
        elif s == i:
            expected = new[:n] + BLANK[n:]
        else:
            expected = old
        check(work[off:off+BLOCK] == expected, "incorrect nested interruption")
    retry(work, start)
    check(work == start and retry(work, start) == 0, "nested recovery or idempotence")


def verify(saved, trial):
    old = saved[SLOT:STOP]
    new = trial[SLOT:STOP]
    check(sweep(old, new, FRAME_BYTES, old) == (69649, 3984), "forward coverage")
    check(sweep(new, old, SPAN, old) == (69649, 0), "return coverage")
    for i in range(17):
        for j in range(17):
            for n, k in ((0, 4096), (112, 111), (256, 4095), (4096, 0)):
                nested(old, new, i, n, j, k)
    check(checked_retry(saved, trial) == saved, "round trip")
    for pos in (0, 0x8000, 0x9000, SLOT-1, STOP, SLOT+NATIVE_BYTES-1, LIMIT-1, LIMIT,
                0x3E0000, 0x3E4000, SIZE-1):
        damaged = bytearray(trial)
        damaged[pos] ^= 1
        try:
            checked_retry(saved, damaged)
        except Rejected as exc:
            check(str(exc) == "outside the 17 sectors", "wrong refusal")
        else:
            raise Rejected("out-of-scope damage admitted")
    print("139298 prefix cuts, 3984 image-only false matches, 1156 paired cuts, 11 spill refusals.")


def stream():
    # Generated test uses no external files, only deterministic distinct data.
    old = bytes(range(256)) * (SPAN // 256)
    new = bytes(x ^ 0x5A for x in old[:FRAME_BYTES]) + old[FRAME_BYTES:]
    for line in sys.stdin:
        args = json.loads(line)
        check(len(args) == 4 and all(type(x) is int for x in args), "expected four integers")
        try:
            nested(old, new, *args)
        except Rejected as exc:
            print(json.dumps([args, str(exc)]), flush=True)
        else:
            print(json.dumps([args, None]), flush=True)


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.argv[1:] == ["--stream"]:
        stream()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        for name in ("sdk", "witness_elf", "native10_app"):
            parser.add_argument(name, type=Path)
        args = parser.parse_args()
        verify(*fixtures(args.sdk, args.witness_elf, args.native10_app)[:2])
