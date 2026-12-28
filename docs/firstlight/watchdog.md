# First Light · watchdog budget

**Offline only.** The loader requests a timeout. It does not hand the app
a lower bound on the time left. A valid profile is necessary but cannot
give the app that guarantee. The [watch probe](../../firmware/supervised/probes/watch.blood)
reads test inputs from simulated SRAM, not a trusted device interface.
Never install it. No watchdog on a board was touched.

## Check the loader request

With the [pinned SDK artifacts](sdk-load.md), run:

```sh
python3 tests/sdk_watchdog.py "$SDK_BUILD"
```

[The replay](../../tests/sdk_watchdog.py) starts inside the saved SDK's
`bootloader_config_wdt`, with a dirty stack. It observes the actual RV32
calls and arguments at ROM entries and models their returns, not the
ROM's behavior. It checks suppression of the RTC flashboot request,
the RTC init and enable requests, the stage-0 RESET_RTC action, and
disabling TG0 flashboot. RC_SLOW requests 1,224,000 ticks (9 × 136,000);
the other three selectors request 294,912 ticks. Only RC_SLOW is in the
Blood experiment. See [bootloader_init.c](https://github.com/espressif/esp-idf/blob/v5.5.7/components/bootloader_support/src/bootloader_init.c)
and the [stage-0 scaling rule](https://github.com/espressif/esp-idf/blob/v5.5.7/components/hal/esp32c6/include/hal/lpwdt_ll.h#L106-L123).

## Check the application

With the [supervised toolchain](supervised.md#build-and-replay):

```sh
python3 tooling/build-supervised.py "$BE" --probe watch --name supervised-watch
python3 tests/supervised_watch.py .local/supervised-watch/supervised.elf
```

[Blood](../../firmware/supervised/watch.blood) starts with the [two-clock
qualification](dual-clock.md). The test supplies **four external promises**
(mask 15): exclusive access, bounded I/O and execution, a trusted LP time
origin and a guaranteed budget. These are not inferred from register values.
The one-shot grant is consumed even if malformed. Its budget must be
32,768–1,224,000 LP ticks; 16,384 ticks are held in reserve. A service
request never extends that budget.

- Require two matching profile reads: quiet CPU and controller, clock
  gates, RTC reset action and scaled stage-0 hold, RTC and SWD protection,
  SWD autofeed, no SWD reset flag and no enabled or pending watchdog
  interrupt. Both timer groups must be accessible with watchdog and
  flashboot off. Forcing a gate on is not part of this probe. A clock-enable
  bit is a policy condition, not a measurement; even a valid board may fail it.
- Each turn must be healthy and sequential with a nonzero acknowledged
  frame count, unchanged or advanced by exactly one. After a fault there
  is no subsequent feed. Between service attempts require less than
  1,600,000 fast ticks and 15,000 LP ticks, using the earlier LP bracket.
- At 320,000 fast ticks or more, recheck the profile and take a fresh LP
  sample. Request unlock, check it, request at most one feed, request
  relock and check it. A failed lock observation gets one final relock
  attempt **without** credit. Never change the watchdog policy. Recheck
  the profile and time before allowing another turn. Each final LP step
  must be forward or equal within 32 ticks; the next bracket may not
  precede the last sample, including across wrap.
- Park codes: 15 grant, 16 profile, 17 progress, 18 time, 19 lock;
  20 indicates a failed internal denial check. A fault after the strobe
  cannot undo it. A successful register transcript cannot prove the
  hardware actually reloaded a counter.

[RV32 tests](../../tests/supervised_watch.py) require the exact bus order,
address, width and write data, plus return to park. Nine accepted traces
and 706 refusals include mismatched selectors, faults before and after
service, time expiry after a previous feed, LP rollback, missed relocks
and attempts to revive a denied watch. Two clean builds matched; REA
identified RV32 little-endian. ELF SHA-256:
`3d543bc0800a6354960ca978aec567826ea32893f63e539047f00529b3c2f295`.
This build includes an optional [session](session.md) cutoff that can
only suppress service. The standalone probe leaves it unset. The original
at `74fa0db` had the same measured outcomes.

This is a finite test, not a reset-loop safeguard. The actual ROM state,
remaining time at entry, physical gate access, real delays and safe
recovery after a trap are still [hardware blockers](boot-review.md).

## Independent deadline experiment

[Run the deadline observer](../../tests/sdk_deadline.py) around the
[full CPU-entry replay](sdk-entry.md) with the same two inputs:

```sh
python3 tests/sdk_deadline.py "$IDF_BUILD" .local/supervised-session/supervised.elf
```

The observer arms a **synthetic** countdown at the compiled SDK's RTC
enable request. The period comes from the preceding stage request, not
the application. In the ordinary fixtures the observation clock advances
at the app's zero-origin, nonwrapping LP samples. Separate delays can be
injected even when those samples stop. This is a discrete event model,
not a bound on how long any instruction takes.

- All eight subsets of accepted reloads for the three observed strobes
  give the same app return value. The nominal strobe samples are 4,570,
  7,290 and 10,011 ticks. With none accepted, expiry remains at 1,224,000;
  with the last accepted it moves to 1,234,011. Every terminal park is a
  self-loop, not a shutdown or reset-loop safeguard.
- Stall after the write key and before each strobe. Check the last live
  tick, expiry at equality, no actual strobe at that point and rejection
  of a late model reload. Observation stops **with the write gate open**.
- Charge 1,224,000 ticks to the loader at image verification: expiry
  precedes handoff. Leave only 2,300 ticks and dishonestly supply the
  usual 68,000-tick grant: the app starts the initial clear but the model
  expires before the first feed. A register profile cannot certify time
  remaining. A real design cannot trust uninitialized RAM as a grant.
- No grant, a held-button timeout and an injected fault while lit all
  lead to terminal loops. External time can still expire there. A fault
  while lit does **not** show a confirmed clear.
- With the PLL or SPI stuck, one synthetic tick per poll block permits
  an assumed 32-tick inherited timer to expire. Without it the test hits
  exactly 50,000 instructions with no host timer expiry; the SDK's later
  RTC enable is not reached.

An expiry is an observer event, not a prediction about silicon. In
particular there is no physical reload acknowledgment, reset execution,
measurement of watchdog tolerance or proof that a later boot recovers.
