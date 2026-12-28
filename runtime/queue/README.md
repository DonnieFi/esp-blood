# Offline radio queue

The [Blood-source service replay](../service-rv32/README.md) replaces
the assembly entry and callback. The original control follows.

With the [First Light toolchain and local blood-esp checkout](../../docs/firstlight/README.md#reproduce-it),
run from the repository root:

```sh
(cd runtime/queue && blood test --engine native)
python3 -B runtime/queue/queue_rv32.py "$BE"
```

The host tests call Blood's `step` directly. The RV32 trials compile the
same code, link only the application and an entry/callback stub, and run
the ELF in Unicorn. The simulator scripts `mock_radio(previous_reply: u32)
-> u32` via register a0. The initial reply is zero; request zero stops.

- `0x10000 | tag`: a receive callback copies one byte into the first free
  slot of a three-slot pool and queues its index. A full two-entry FIFO
  (reply 2) or exhausted pool (3) leaves ownership with the caller.
- `0x20000`: give the oldest queued slot to a task. Return 1 if empty,
  otherwise a ticket `(one_based_slot << 8) | tag`. The task keeps the
  slot until release, even when the FIFO is empty.
- `0x30000 | ticket`: free only a matching task-owned slot. Invalid
  requests return 4. Successful receive and release return zero.

Each request is one indivisible step. Scripts interleave bursts, dispatches
and out-of-order completions. A tag must not be reused for the same slot
while a stale completion is possible. This is not a vendor ABI, real-time
scheduler, concurrent ISR test or hardware/radio validation.
