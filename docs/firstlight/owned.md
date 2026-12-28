# First Light · conditional Blood-owned startup

**Simulation only. Do not install.** Can the first mutable instructions
hand off a time budget to the app **without** an SDK bootloader or
simulator-supplied grant? Yes under a narrow, explicitly modeled initial
state. We have **not** shown that the ESP32-C6 ROM supplies that state.
In particular, the documented watchdog power-up profile is **refused**.

## What changed

The [single SRAM envelope](direct.md#direct-sram-envelope) now carries a
[Blood startup and application](../../firmware/supervised/probes/owned.blood)
in one ELF. The model supplies the bytes from a pinned, checked load,
not from a host jump into the application. There is no separate C loader,
OS, radio, writable argument block, simulated SRAM ticket or call to
`grant`. The reset code, clock qualification, pin checks, transmitter and
bounded button exercise share the earlier implementation. No flash reader,
ROM implementation, recovery mechanism or secure-boot decision is included.

1. Require quiet CPU and clock gates, power-on cause with reset flag
   clear, SWD autofeed, no relevant interrupt, and both timer groups'
   watchdogs and flashboot off. Require **exactly** inactive RTC
   CONFIG0 `0x00012214`, hold 200000 and write gate closed. This differs
   from the [register defaults](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/register/soc/lp_wdt_reg.h):
   bit 12, FLASHBOOT, defaults to **one**. An inactive EN bit alone is
   not evidence of a stopped watchdog. Never disable an active one.
2. Check interrupts again and [qualify both clocks](dual-clock.md).
   Repeat the inactive checks including selector continuity and require
   SYSTIMER active immediately before the ownership sequence. Take the
   **earlier LP sample** of the last clock bracket as the origin, before
   the watchdog write gate opens.
3. Check unlock, hold and stage configuration. Stage 0 requests RESET_RTC
   with no later actions, no pause-in-sleep, no flashboot. The hold times
   `2 << selector` yields 1,224,000 nominal ticks for all four selectors.
   Follow the [pinned HAL's order](https://github.com/espressif/esp-idf/blob/v5.5.7/components/hal/wdt_hal_iram.c#L146-L154):
   strobe the inactive counter, then enable. Check activation. Request relock
   even on a detected error after unlock. One extra relock request on a failed lock observation
   does not restore eligibility. There is no retry of activation or undo.
4. Check the running profile, LP interrupts, and time before claiming
   pins. Recheck around configuration. The direct variant adds a new
   [reservation](session.md) with output still disabled and a strict
   limit of **less than** 160,000 fast and 2,048 LP ticks since the
   previous reservation. Recheck LP conflicts, routes, enables,
   SYSTIMER, exact RTC CONFIG0 and lock just before enabling GPIO8.
   The two last tests are not an atomic transaction.
5. The [finite session](session.md) requests clear, colour and clear.
   Service after activation requires progress. A service request **never**
   advances the program's original time allowance. The program does
   not sleep. Once enabled, the shared service path checks the supervised
   [profile mask](watchdog.md), not every CONFIG0 bit on every turn.
   Exclusive access and continued clock progress are assumptions.

## Reproduce without a device

Use the [direct tools](direct.md#run-both-experiments) and esptool 5.7.0.

```sh
python3 tooling/direct.py owned b1 --build "$BE" --check
elf=.local/supervised-owned-b1/supervised.elf
python3 tests/direct_owned.py "$elf"
python3 tests/direct_refusals.py "$elf"
python3 tests/direct_output.py "$elf"
```

[Two builds](direct-owned.json) matched. REA identified little-endian
RV32. Of 11,278 executable bytes, 10,966 are attributed to Blood roots,
28 to glue, 52 to inline assembly and 232 to alignment. Zero runtime C,
vendor and unassigned bytes. The in-memory envelope is 11,360 bytes.
That is **not** a size comparison with a networked firmware or with a
general-purpose loader.

- [Eight runs](../../tests/direct_owned.py) cover cold/active SYSTIMER,
  four divisors and all four permitted route pairs. Each entered with a
  dirty stack and reached a terminal park with three decoded frames,
  one initial strobe, one activation, three service requests and GPIO8
  disabled. Deepest stack data observation: 424 bytes. The bus model
  separately checks protected register writes; the stack observer rejects
  out-of-stack SRAM data and reads of uninitialized bytes.
- [333 refusals](../../tests/direct_refusals.py) before pin acquisition
  include normal and flashboot watchdog conflicts, selector drift, lost
  writes, missed locks and time faults. Two more sessions cross independent
  clock wraps. Two dropped relocks can leave the write gate open; the
  program parks without using GPIO. Reaching park is not physical recovery.
- [21 more faults](../../tests/direct_output.py) before output enable
  include a newly opened lock, pause bit, lost timer, late setup,
  route or enable drift. Refusing a known-bad snapshot does not prove
  there is no intervening change after the final check.

**Limit:** A correct readback cannot establish that the initial strobe
actually reset a counter, or that it counts at all. The exercise assumes
an accessible, bounded, exclusive bus and the stated clock, counter and
reset semantics. There is no measurement of the real reset state, LP/fast
clock ratio, stack bound or LED output. An expiry can interrupt any
operation or cause repeated entry. The [hardware decision](boot-review.md)
remains NO-GO.

## Countdown and restart limits

```sh
python3 tests/direct_counter.py "$elf"
```

An [external observer](../../tests/direct_counter.py) separates the compiled
program's strobe requests from the *effects* of those requests. It advances
at scripted LP sample times, with an optional stall before a scalar write.
The program never sees the observer or its expiry. This is not a cycle model.

- The last sample before arm is 1,297. For both a full initial period
  and an unobserved stale remainder of 20,000 ticks, all eight subsets
  of effective service give identical bus histories through sample 11,497.
  The firmware requests service at 4,570, 7,290 and 10,011. All sixteen
  reach the same terminal loop. Expiry wins at the deadline in each model.
  A frozen countdown also reaches the same loop but never expires.
- A stall before each service strobe can end the observation with the key
  still open. Hidden remainders of 1, 200, 500 and 7,000 ticks with no
  effective service cut off before enable of GPIO8, after enable but
  before a frame, after clear, and after colour respectively. **There
  is no guaranteed final clear.**
- Fresh CPU instances supplied with the same power-on profile repeat
  the entire output. An observed [system RTC watchdog cause 0x10](https://github.com/espressif/esp-idf/blob/v5.5.7/components/soc/esp32c6/include/soc/reset_reasons.h),
  a flashboot profile, or an already enabled RTC instead refuses before
  any peripheral write. These are independent starts, **not** reset
  propagation, a retained attempt counter or a recovery demonstration.
