# A/B store on simulated RV32

From the repository root, use the [First Light tool versions and pinned
local blood-esp checkout](../../docs/firstlight/README.md#reproduce-it).
With Blood and LLVM on `PATH`, Unicorn and pyelftools on `PYTHONPATH`,
and `BE` set to that checkout:

```sh
/usr/bin/python3 -B tests/store_rv32.py "$BE"
```

The local package marker keeps this entry out of the parent clock build.
This is a staged fixture, not a separately buildable application.

The test stages the unchanged [store](../store/store.blood), its package,
the [host RAM NOR mock](../store/store_tests.blood) and this entry in a
fresh directory under `.local/`. The mock file is named `nor.blood` there
because release builds skip `*_tests.blood`. The host tests are not run.
The pinned lowerer checks the application's exact imports: a byte copy
bounded to 336 bytes and three non-returning Blood traps. The linker trace
must contain only `entry.o` and `app.o`, with no unresolved symbols.

Blood runs on RV32 in Unicorn with a 48 KiB stack including the 32 KiB
mock. It saves and loads 336 synthetic bytes, cuts a replacement one byte
short of its final magic (expecting -6), reloads the original into a fresh
buffer, then retries and loads the replacement. Python observes the entire
mock at each load and checks both slots, including headers, CRCs and the
torn magic. The hook assumes Blood 0.0.25's RV32 argument and struct layout.

Only executable code and the stack are mapped. No peripherals, ROM, SDK,
C runtime, physical flash, real profile, boot or power-loss test is involved.
