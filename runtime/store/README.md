# Blood A/B store — host simulation only

With Blood 0.0.25 on PATH, from the repository root:

```sh
cd runtime/store
blood check
BLOOD_NO_VERDICT_CACHE=1 blood test --engine native
blood lint
```

The tests run the Blood store against a 32 KiB RAM array. The mock
erases 4 KiB sectors to FF, programs by bitwise AND and checks aligned,
page-bounded writes. A byte budget stops an operation after a prefix has
changed. Recovery calls `load` on the remaining bytes; no slot choice is
cached. Tests cut an erase seven bytes in and stop before each of 352
programmed bytes (336 payload, 16 header), then complete a retry. They also
cover corrupt payloads and headers, failure while replacing a corrupt copy,
empty and full slots, length limits, reserved sequences and wraparound.
A wrapper reports success for a skipped erase or a one-byte-short payload,
metadata or magic write, then allows later writes. Tests check that a short
payload or metadata write leaves magic erased and the prior value still loads.

## Comparison with blood-esp

Source comparison only: [flash_store.c at 39098ca5](https://github.com/nskier/blood-esp/blob/39098ca5f6d9c5b92ae1b49b77b263cda110ee06/compiler/wifi_rt/flash_store.c),
where `esp_flash_load/save` forward to `wifi_flash_load/save`. No C or
device code is run. Offsets 0 and 16384 correspond to 0x3e0000 and
0x3e4000 upstream. Each slot starts with four little-endian u32s: magic
0x42435356, sequence, length (0–16368), and IEEE CRC-32 of just the payload.
The payload follows at +16; final word padding is FF. The 336-byte test checks
the stored bytes against a synthetic fixture reproducible with Python:

```python
import struct, zlib
data = bytes(i % 256 for i in range(336))
print(struct.pack("<4I", 0x42435356, 1, len(data), zlib.crc32(data)).hex())
# 565343420100000050010000fef391bb
```

Both skip 0 and 0xffffffff, validate CRC before choosing the slot to
replace, erase only required sectors and write the header last. Save returns
0 on success; load returns the byte count (0 also means no valid slot).
Size errors return -2; erase, payload and commit failures return -4/-5/-6.

Differences and limits:

- Upstream compares sequences numerically, so 0xfffffffe beats 1 after
  rollover. Blood uses modular distance, assuming versions less than half
  a cycle apart. Ties and exact half-range prefer A.
- Blood programs the last 12 header bytes before the 4-byte magic, rather
  than programming all 16 together. A prefix cut cannot publish a partial
  header even if the CRC ends in FF. The CRC does **not** cover the sequence;
  arbitrary metadata corruption or non-prefix erase damage can misorder slots.
- Blood checks for erased magic immediately after the first sector erase.
  Otherwise, a skipped first erase followed by a second erase could restore
  a newer slot's corrupt payload to its original FF tail and valid CRC.
  Unlike upstream, Blood also reads back each programmed range before
  proceeding or reporting success.
  Mismatches use the same stage errors (-4/-5/-6). This assumes operations
  cannot disturb bytes outside their addressed range.
- The trait assumes stable, infallible byte reads. Blood verifies before
  copying to the destination. There is no null pointer, unlock, ROM, cache,
  IRQ or hardware backend. These host tests are not evidence of physical
  power-loss safety, RV32 execution or integration with firmware. The
  [separate RV32 replay](../store-rv32/README.md) tests the same Blood
  policy and RAM mock on an emulated CPU.
