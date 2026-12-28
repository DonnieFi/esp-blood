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
const out = process.env.FIRSTLIGHT_WAKE_DIR ?? local("../.local/wake-gate");
const driver = local("./wake_property.py");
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
  if (!worker.stdin.writable) throw new Error("wake worker unavailable");
  const timer = setTimeout(() => worker.kill(), 10000);
  try {
    worker.stdin.write(JSON.stringify(args) + "\n");
    const reply = await replies.next();
    if (reply.done) throw new Error("wake worker stopped before output");
    deepStrictEqual(JSON.parse(reply.value), [args, null]);
  } finally {
    clearTimeout(timer);
  }
}

propTest("Blood OPEN requires a new reply before a ticket, completion or poll",
  property(gen.int({ min: 1, max: 16 }), upTo(1), upTo(2), upTo(0xffffffff), upTo(255),
    (turn, mode, kind, value, fill) => trial([turn, mode, kind, value, fill]))
    .example([1, 1, 0, 0, 0]).example([2, 1, 2, 1, 0xa5]).example([16, 1, 1, 0, 0x5a])
    .example([16, 0, 2, 0xffffffff, 0xff]).example([16, 1, 2, 15, 0]));
