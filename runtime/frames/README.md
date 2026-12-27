# Ethernet frame boundary — host mock only

From the repository root with Blood 0.0.25 on PATH:

```sh
cd runtime/frames
blood check
BLOOD_NO_VERDICT_CACHE=1 blood test --engine native
blood lint
```

These tests run [Blood code](frames.blood) with synthetic bytes and no
FFI. Each `Radio {}` starts empty and link-down. It models two calls **below**
`blood_net.FrameDev`, not a replacement for the service or the Wi-Fi runtime.

## Where the boundary sits

In `blood-node/app/board.blood` (4ba68c7d, lines 4–12 and 37–47), the
`blue.Frames` layer adapts `blood_net.FrameDev` to the extern `Radio` service.
It passes a mutable pointer and `min(dst.len(), MAX_FRAME)` to
`wifi_rt_poll_rx`, rejects TX lengths beyond the slice before passing a
pointer and length to `wifi_rt_send_tx`, and maps a nonzero TX result to
`true`. Both lengths and results are u32. The third method, `now_ms`, calls
`wifi_rt_now_ms` and is out of scope. The board overlay and upstream
`net/blood_net/types.blood` both set `MAX_FRAME` to 1536.

Source comparison: [blood-esp at 39098ca5](https://github.com/nskier/blood-esp/tree/39098ca5f6d9c5b92ae1b49b77b263cda110ee06),
`compiler/wifi_rt/wifi_rt.h` and `wifi_phy_c6.c:592–650`:

- **RX injection:** `receive` takes a slice instead of the C callback's
  pointer, u16 length and opaque buffer handle. Like `wifi_rx_cb_ap`, it
  copies 1–1536 bytes into a 12-slot FIFO, returning 0. Zero and oversize
  are discarded with **the same 0**; a full queue rejects a valid frame
  with 0x101 without overwriting data. C frees a non-null handle even on
  rejection, outside the critical section. The mock never owns the caller's
  buffer; it holds only a copy.
- **RX poll:** empty or zero capacity returns 0 without consuming. Otherwise
  `poll_rx` returns bytes copied and consumes one whole frame even when
  truncated. The mock also bounds the copy by the actual slice size, which
  raw C cannot check.
- **TX:** `send_tx` returns 1 only for a link-up, in-bounds 14–1536 byte
  prefix accepted with `tx_rc == 0`; busy or any error returns 0. The
  mock owns a synchronous copy until `take_tx` drains it. An empty or
  undersized drain returns 0 without changing the slot. **One pending TX
  is a mock limit**, not a measured driver capacity. C calls
  `esp_wifi_internal_tx` and counts successful submissions; its TX-done
  callback decrements an in-flight count. Acceptance is not delivery.

## What still supplies the real radio

In the pinned Wi-Fi build (`compiler/ir_pipeline/retarget_rv32.py`),
`blood_rt_wifi.c` supplies runtime glue as LLVM IR. The link also uses
`start_wifi.S` (entry, interrupts and context switching), `wifi_osi.c`
(scheduler, heap, clock and OS callbacks), `wifi_phy_c6.c` (bring-up and
frame bridge), `flash_store.c` (persistence), `esp32c6_wifi.ld` and
`rom/*.ld` symbol maps.

The link group includes these prebuilt Espressif archives, pinned by
`fetch_blobs.py` to esp-rs/esp-wifi-sys 86817c27:
`libcoexist.a`, `libcore.a`, `libespnow.a`, `libmesh.a`, `libnet80211.a`,
`libphy.a`, `libpp.a`, `libsmartconfig.a`, `libwapi.a`,
`libwpa_supplicant.a`, `libprintf.a`, `libregulatory.a`. These are link
inputs, not proof that every archive contributes live code.

Host tests do not verify the RV32 ILP32 calling convention, OS callback
table layout, callback context or ordering, buffer lifetime, or the C
comment's synchronous TX-copy assumption against those binaries. No raw
pointers, interrupts, RF, calibration, hardware or delivery are exercised.
