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
const elf = process.env.FIRSTLIGHT_WITNESS_ELF ??
  local("../.local/supervised-witness-readya/supervised.elf");
const gap = () => gen.int({ min: 1, max: 524288 });

// Reuse only the parsed ELF. Each case requires three new RV32 machines.
const worker = spawn("python3", ["-B", local("./rtc_witness.py"), elf, "--stream"],
  { stdio: ["pipe", "pipe", "inherit"] });
const closed = once(worker, "close");
const replies = createInterface({ input: worker.stdout })[Symbol.asyncIterator]();
after(async () => {
  worker.stdin.end();
  deepStrictEqual(await closed, [0, null]);
});

async function trial(args) {
  if (!worker.stdin.writable) throw new Error("RTC witness worker unavailable");
  const timer = setTimeout(() => worker.kill(), 10000);
  try {
    worker.stdin.write(JSON.stringify(args) + "\n");
    const reply = await replies.next();
    if (reply.done) throw new Error("RTC witness stopped before output");
    deepStrictEqual(JSON.parse(reply.value), [args, null]);
  } finally {
    clearTimeout(timer);
  }
}

propTest("Blood RTC witness distinguishes the last admissible capture, one tick late and lost rotation",
  property(gen.int({ min: 0, max: 3 }), gap(), gap(), (d, a, b) => trial([d, a, b]))
    .example([0, 1, 1]).example([1, 524288, 1])
    .example([2, 1, 524288]).example([3, 524288, 524288]));
