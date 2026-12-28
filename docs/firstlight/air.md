# Offline frame port: the boundary, not the radio

This is an **RV32-only experiment**, not a Wi-Fi connection or a flash image.
No sockets, RF, calibration, device identifiers, credentials, interrupt callbacks
or hardware access. The [physical NO-GO](boot-review.md) is unchanged.

[air.blood](../../runtime/air/air.blood) implements nine frame-facing ILP32
signatures from [the pinned header](https://github.com/nskier/blood-esp/blob/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/compiler/wifi_rt/wifi_rt.h):
`wifi_rt_on_event`, `wifi_rt_status`, `wifi_rt_now_ms`, `wifi_rt_get_mac`,
`wifi_rt_poll_rx`, `wifi_rt_send_tx`, `wifi_rt_rx_count`, `wifi_rt_rx_drops`
and `wifi_rt_tx_count`. The pinned C implementation is a **reference**, not a
linker input. Signatures here mean register-level shape, not driver equivalence.
There is no startup of the radio, AP/STA configuration or reconnect worker.

## Run from the repository root

Use the [network lab](network.md) prerequisites and a local checkout of
`nskier/blood-esp` in `$BE`; each build needs a fresh lowercase alphanumeric tag.

```sh
python3 -B tooling/build_air.py "$BE" port1
python3 -B tooling/build_air.py "$BE" port2
cmp .local/air-port1/provenance.json .local/air-port2/provenance.json
python3 -B tests/air_rv32.py .local/air-port1
python3 -B tests/air_evidence.py .local/air-port2
```

[The pin and byte ledger](air.json) cover source and generated inputs,
lowered roots, link trace, disassembly, symbols and ELF. With the pinned
compiler, 2,318 executable bytes split into 2,178 attributed to Blood roots
(including the test app, memory helpers, reset and trap),
36 generated glue, 36 explicit inline assembly and 68 alignment. No C or vendor objects linked by this build and no unknown RX bytes. Another 12 read-only bytes are three
status values, not executable addresses. This is attribution after lowering,
not a claim that every byte was written in Blood. The host toolchain and
simulator are not firmware. The RAM layout reserves 128 KiB including a 4 KiB
unmapped low guard and **another 24 KiB** for port state and frame storage.

The builder changes calling conventions, inserts ILP32 pointer casts and
changes Blood unit returns to void. The ledger verifies the exported, caller
and optimized shapes and conventions separately. It replays LLVM linking,
optimization, RV32 object generation and the final single-object link, then checks
the placement and encoding against the object, map and disassembly. The
[compiled caller](../../runtime/aircheck/main.blood) runs from reset to park
on two RAM fills. Its trace covers 37,888 ordered zero stores before use and
22 calls per boot. A second harness calls the actual exports with preserved
register sentinels and one external, simulated caller page. Sixteen independent
mutations exercise signatures, map, instruction, permission, data and relink
checks. None replaces the pinned positive case.

## Semantics and deliberate limits

- One cooperative caller, no preemption. Only the bounded, caller-owned
  extent of a buffer may be used; it must not alias a live callee frame.
  A range check alone cannot prove ownership. All accesses here are SRAM,
  including the word helpers whose shared symbol names contain `mmio`.
- `lab_begin` takes AP (0) or station (1) once per cold run. Example MACs are
  fixed local test values. The event payload is never dereferenced. Status
  exposes link bit 0, station bit 1, and the low eight count bits at 8–15.
  `lab_tick` sets nondecreasing synthetic milliseconds, not a physical clock.
- `lab_ingress` copies up to 1,536 bytes into a 12-slot FIFO. A fresh positive
  ticket is released once after the copy or discard, including invalid input.
  Zero requests no release. Replays return 0x102; a valid frame with no slot
  increments drops and returns 0x101. A short poll consumes the entire frame.
  The raw queue does **not** purge on link loss, so a session driver must
  fence old frames, even for a down/up transition between polls.
- Successful send stages a copy of 14–1,536 bytes. One outstanding slot
  instead of the upstream multiple in-flight model. Only an exact
  `lab_complete` ticket retires it, even after a disconnect. Acceptance is
  not delivery. The last possible positive TX ticket is 0xffffffff; there
  is no reuse within a run. Tickets do not survive cold reset: a real driver
  must quiesce previous callbacks first. There is no proof of concurrent
  ISR safety, DMA coherence or vendor buffer release on silicon.

## Storage and lifecycle checks

```sh
python3 -B tests/air_queue.py .local/air-port1
export TEAR_ROOT="$(npm root -g)/@anomaly/tear"
FIRSTLIGHT_AIR_DIR=.local/air-port1 node --test tests/air.tear.test.mjs
```

The [deterministic checks](../../tests/air_queue.py) cover both buffer windows,
unaligned caller data, exact endpoints, a one-byte overrun on either side,
zero/invalid extents, a full ring with an additional arrival, and 50 accepted
frames across four wraps. An access observer checks the order of every byte
copy and of metadata publication on the ring and TX paths. It also checks
release on invalid input and exhaustion, short reads, invalid queue metadata,
busy and locally rejected transmissions, wrap of telemetry counters but not
ownership tickets, AP counts across 255 and 64-bit milliseconds.

The [Tear property](../../tests/air.tear.test.mjs) varies initial head position,
payload, frame length and capacity against a separate deque. Each generated
or shrunk example boots a fresh CPU. Only the verified immutable image is
reused by the runner. The property models neither concurrency nor a real PHY.
