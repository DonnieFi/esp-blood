import { deepStrictEqual } from "node:assert";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { after } from "node:test";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));
const local = name => fileURLToPath(new URL(name, import.meta.url));
const out = process.env.FIRSTLIGHT_AIR_DIR ?? local("../.local/air-gate");
const driver = local("./air_property.py");
const upTo = max => gen.int({ min: 0, max });
execFileSync("python3", ["-B", local("./air_queue.py"), out], { stdio: "pipe", timeout: 10000 });

// Pin/replay LLVM once per runner. Send each generated or shrunk case to an isolated CPU.
const worker = spawn("python3", ["-B", driver, out, "--stream"], { stdio: ["pipe", "pipe", "inherit"] });
const stopped = once(worker, "close");
const replies = createInterface({ input: worker.stdout })[Symbol.asyncIterator]();
after(async () => {
  worker.stdin.end();
  deepStrictEqual(await stopped, [0, null]);
});
async function trial(args) {
  if (!worker.stdin.writable) throw new Error("frame worker unavailable");
  const timer = setTimeout(() => worker.kill(), 10000);
  try {
    worker.stdin.write(JSON.stringify(args) + "\n");
    const reply = await replies.next();
    if (reply.done) throw new Error("frame worker stopped before output");
    deepStrictEqual(JSON.parse(reply.value), [args, null]);
  } finally {
    clearTimeout(timer);
  }
}

propTest("Blood frame ring preserves ownership through wrap, full and short poll",
  property(upTo(2147483647), upTo(11), upTo(1537), upTo(1537), (seed, offset, len, cap) =>
    trial([seed, offset, len, cap])).example([0, 0, 0, 0]).example([1, 11, 1, 1536]).example([2, 11, 1536, 0])
    .example([3, 11, 1536, 1535]).example([4, 10, 1536, 1536])
    .example([5, 3, 1537, 1537]).example([2147483647, 7, 14, 13]));
