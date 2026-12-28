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
const out = process.env.FIRSTLIGHT_LEASE_DIR ?? local("../.local/lease-gate");
const driver = local("./lease_property.py");
const upTo = max => gen.int({ min: 0, max });
execFileSync("python3", ["-B", local("./lease_edges.py"), out], { stdio: "pipe", timeout: 10000 });

// Pin/replay LLVM once per runner. Send each generated or shrunk case to an isolated CPU.
const worker = spawn("python3", ["-B", driver, out, "--stream"], { stdio: ["pipe", "pipe", "inherit"] });
const stopped = once(worker, "close");
const replies = createInterface({ input: worker.stdout })[Symbol.asyncIterator]();
after(async () => {
  worker.stdin.end();
  deepStrictEqual(await stopped, [0, null]);
});
async function trial(args) {
  if (!worker.stdin.writable) throw new Error("lease worker unavailable");
  const timer = setTimeout(() => worker.kill(), 10000);
  try {
    worker.stdin.write(JSON.stringify(args) + "\n");
    const reply = await replies.next();
    if (reply.done) throw new Error("lease worker stopped before output");
    deepStrictEqual(JSON.parse(reply.value), [args, null]);
  } finally {
    clearTimeout(timer);
  }
}

propTest("Blood lease expiry distinguishes accepted renewal from duplicate and rejected replies",
  property(gen.int({ min: 1, max: 4294967295 }), upTo(3), upTo(3), gen.int({ min: -1, max: 1 }),
    (seconds, origin, mode, delta) => trial([seconds, origin, mode, delta]))
    .example([1, 1, 0, -1]).example([1, 3, 0, 0]).example([119, 2, 2, 0])
    .example([120, 0, 2, 0]).example([120, 1, 3, 0]).example([121, 0, 1, 1])
    .example([4294967295, 3, 2, 1]).example([4294967295, 2, 0, 0]));
