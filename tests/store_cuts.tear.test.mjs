import { deepStrictEqual } from "node:assert";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createRequire } from "node:module";
import { createInterface } from "node:readline";
import { after } from "node:test";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));
const local = name => fileURLToPath(new URL(name, import.meta.url));
const elf = process.env.FIRSTLIGHT_STORE_ELF ?? local("../.local/store-cuts-readya/store.elf");
const upTo = max => gen.int({ min: 0, max });

// Keep the parser, never the emulated CPU or NOR, across generated trials.
const proc = spawn("python3", ["-B", local("./store_cuts.py"), elf, "--stream"],
  { stdio: ["pipe", "pipe", "inherit"] });
const closed = once(proc, "close");
const replies = createInterface({ input: proc.stdout })[Symbol.asyncIterator]();
after(async () => {
  proc.stdin.end();
  deepStrictEqual(await closed, [0, null]);
});
async function trial(args) {
  if (!proc.stdin.writable) throw new Error("store probe unavailable");
  const timer = setTimeout(() => proc.kill(), 10000);
  try {
    proc.stdin.write(JSON.stringify(args) + "\n");
    const reply = await replies.next();
    if (reply.done) throw new Error("store probe stopped before output");
    deepStrictEqual(JSON.parse(reply.value), [args, null]);
  } finally {
    clearTimeout(timer);
  }
}

propTest("Blood A/B store recovers on a fresh RV32 CPU across commit and retry",
  property(upTo(1), upTo(1), upTo(4448), upTo(255), upTo(1),
    (slot, wrap, cutoff, fill, halt) => trial([slot, wrap, cutoff, fill, halt]))
    .example([0, 0, 0, 0, 1]).example([1, 1, 1, 255, 0])
    .example([0, 1, 4095, 255, 1]).example([1, 0, 4096, 0, 0])
    .example([0, 0, 4336, 0x5a, 0]).example([1, 1, 4432, 0xa5, 1])
    .example([1, 0, 4444, 0x5a, 1]).example([0, 1, 4447, 0xa5, 0])
    .example([1, 0, 4448, 0, 1]).example([0, 1, 4448, 255, 0]));
