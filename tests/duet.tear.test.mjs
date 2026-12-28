import { deepStrictEqual } from "node:assert";
import { spawn } from "node:child_process";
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
const out = process.env.FIRSTLIGHT_DUET_DIR ?? local("../.local/duet-confirmed-ready");
const driver = local("./duet_faults.py");
const upTo = max => gen.int({ min: 0, max });

// Pin/replay LLVM once per runner. Send each generated or shrunk case to an isolated CPU.
const worker = spawn("python3", ["-B", driver, out, "--stream"], { stdio: ["pipe", "pipe", "inherit"] });
const stopped = once(worker, "close");
const replies = createInterface({ input: worker.stdout })[Symbol.asyncIterator]();
after(async () => {
  worker.stdin.end();
  deepStrictEqual(await stopped, [0, null]);
});
async function trial(args) {
  if (!worker.stdin.writable) throw new Error("Duet worker unavailable");
  const timer = setTimeout(() => worker.kill(), 10000);
  try {
    worker.stdin.write(JSON.stringify(args) + "\n");
    const reply = await replies.next();
    if (reply.done) throw new Error("Duet worker stopped before output");
    deepStrictEqual(JSON.parse(reply.value), [args, null]);
  } finally {
    clearTimeout(timer);
  }
}

propTest("Blood duet refuses a damaged handoff before the next publish",
  property(gen.int({ min: 1, max: 7 }), upTo(5), upTo(0xffffffff), upTo(255),
    (turn, kind, seed, fill) => trial([turn, kind, seed, fill]))
    .example([1, 4, 2, 0xa5]).example([2, 4, 3, 0x5a])
    .example([3, 4, 4, 0]).example([4, 4, 5, 0xff])
    .example([1, 1, 343, 0xa5]).example([3, 1, 342, 0x5a])
    .example([4, 0, 4, 0]).example([5, 3, 335, 0xff])
    .example([6, 4, 0, 0]).example([7, 5, 0xffffffff, 0xff]));
