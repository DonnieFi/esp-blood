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
const loader = process.env.FIRSTLIGHT_FLIGHT_DIR ?? local("../.local/flight-ready");
const out = process.env.FIRSTLIGHT_DUET_DIR ?? local("../.local/duet-confirmed-ready");
const driver = local("./flight_header.py");
const upTo = max => gen.int({ min: 0, max });

// Pin ELF identities once per runner. Send each generated or shrunk case to an isolated CPU.
const worker = spawn("python3", ["-B", driver, loader, out, "--stream"], { stdio: ["pipe", "pipe", "inherit"] });
const stopped = once(worker, "close");
const replies = createInterface({ input: worker.stdout })[Symbol.asyncIterator]();
after(async () => {
  worker.stdin.end();
  deepStrictEqual(await stopped, [0, null]);
});
async function trial(args) {
  if (!worker.stdin.writable) throw new Error("Flight worker unavailable");
  const timer = setTimeout(() => worker.kill(), 10000);
  try {
    worker.stdin.write(JSON.stringify(args) + "\n");
    const reply = await replies.next();
    if (reply.done) throw new Error("Flight worker stopped before output");
    deepStrictEqual(JSON.parse(reply.value), [args, null]);
  } finally {
    clearTimeout(timer);
  }
}

propTest("Blood Flight refuses a changed field or pad before copying either section",
  property(upTo(13), gen.int({ min: 1, max: 0xffffffff }), upTo(255),
    (field, bits, fill) => trial([field, bits, fill]))
    .example([0, 1, 0x5a]).example([1, 32, 0xa5])
    .example([2, 0x40000, 0]).example([3, 3, 0xff])
    .example([4, 0xc000, 0x55]).example([5, 4, 0xaa])
    .example([6, 0xc000, 0]).example([7, 2, 0xff])
    .example([8, 4, 0x42]).example([9, 0xffffffff, 0])
    .example([10, 0x80000000, 0]).example([11, 1, 0x80])
    .example([12, 128, 0xff]).example([13, 1, 0x5a]));
