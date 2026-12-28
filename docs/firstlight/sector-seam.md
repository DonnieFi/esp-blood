# Blue Eyes C6 · where the trial image ends

**Offline only.** The SDK verifies an application, not everything in
the erase sectors containing it. In this model, 3,984 bytes used by the
original application share the last sector with the much shorter
[RTC diagnostic](witness.md). All 3,984 are non-erased in the pinned
native10 build. A correct diagnostic digest says nothing about them.

| Pinned fixture, not a device command | Size |
|---|---:|
| Synthetic medium | 4,194,304 bytes |
| Original native10 application | 790,368 bytes |
| Diagnostic image in memory | 65,648 bytes |
| Sector-aligned overlap at the factory slot | 17 × 4,096 = 69,632 bytes |
| Diagnostic bytes in sector 17 | 112 |
| Remaining original bytes in sector 17 | 3,984 |

## Two checks with different jobs

The [sector test](../../tests/sector_seam.py) constructs two full
references from checked build products and synthetic canaries. They
differ only in the diagnostic's extent. There are no captured settings.
In each direction the model erases one sector at a time, in order,
and checks every possible programmed prefix (0 through 4,096 inclusive).
It verifies the prefix, erased remainder and untouched suffix before
retrying the original 17-sector region from an immutable reference.

- 139,298 cut points: 17 × 4,097 in each direction. **3,984** forward
  cuts match the entire diagnostic before the whole region matches.
  No reverse cut falsely matches the original: it spans the entire region.
- 1,156 paired cuts cover all 17 × 17 ordered sector pairs with four
  prefix combinations each. [Tear](../../tests/sector_seam.tear.test.mjs)
  independently varies both positions and lengths on synthetic bytes.
  The retry must converge and a second retry must change nothing.
- Full-medium checks on selected states require both surrounding spans
  to match before recovery, and all 4 MiB to match afterward. Eleven
  single-byte changes outside the allowed area, including the first byte
  of the next sector, the loader, table and settings offsets, stop the
  model rather than widening that area.

The [SDK test](../../tests/sdk_seam.py) executes the pinned ESP-IDF
5.5.7 RV32 `bootloader_load_image` function with the original verification
checks, modeled ROM services and synthetic flash. It checks the normal
return, saved registers, coverage, checksum, digest comparison and
metadata. The larger original uses ten virtual pages plus the descriptor
alias and a separate six-million-instruction cap. **It does not execute
either application or model recovery transport.**

- At 112, 113, 255, 256 and 4,095 bytes back in the final sector the
  SDK accepted the diagnostic. Its ordered read trace, mappings and
  metadata matched the complete case. The full readback did not match.
  Five simulated recoveries subsequently matched the full reference
  and reproduced the original app's SDK verification.
- A one-bit error in either endpoint of the 3,984-byte region is
  invisible to the diagnostic verification but fails the original
  app's checksum. A missing header, one erased data byte and one
  erased digest byte in the diagnostic are separate refusal controls.

The model assumes an intact reference and ordered byte prefixes, not
atomic erases, page behavior, stable power or actual boot safety. Do not
infer any real erase footprint from these fixtures. A later, separately
approved test needs exact live boundaries, exclusive recovery access
and verified full readback **before** allowing the board to boot. The
[hardware decision](boot-review.md) remains **NO-GO**.

## Reproduce on Linux

Use the [witness toolchain](witness.md#reproduce), pinned SDK build and
the matching 790,368-byte **application build**, never a dump, credentials
or a device. `NATIVE10_APP` is the original native10 `blue-4m.bin` build
product. Keep the dependencies local. Use a fresh tag; omit the build
line if the witness replay already produced `readya`.

```sh
python3 -B tooling/build_witness.py readya --build "$BE" --check
elf=.local/supervised-witness-readya/supervised.elf
python3 -B tests/sector_seam.py "$IDF_BUILD" "$elf" "$NATIVE10_APP"
python3 -B tests/sdk_seam.py "$IDF_BUILD" "$elf" "$NATIVE10_APP"
TEAR_ROOT="$(npm root -g)/@anomaly/tear" PBT_SEED=65648 node --test tests/sector_seam.tear.test.mjs
```

Neither test exports an image, a restore file or a device command.
The generated property does not require any application build files.
