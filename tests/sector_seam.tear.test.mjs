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
const sector = () => gen.int({ min: 0, max: 16 });
const length = () => gen.int({ min: 0, max: 4096 });

const worker = spawn("python3", ["-B", local("./sector_seam.py"), "--stream"],
  { stdio: ["pipe", "pipe", "inherit"] });
const closed = once(worker, "close");
const replies = createInterface({ input: worker.stdout })[Symbol.asyncIterator]();
after(async () => {
  worker.stdin.end();
  deepStrictEqual(await closed, [0, null]);
});

async function trial(args) {
  if (!worker.stdin.writable) throw new Error("sector recovery worker unavailable");
  const timer = setTimeout(() => worker.kill(), 10000);
  try {
    worker.stdin.write(JSON.stringify(args) + "\n");
    const reply = await replies.next();
    if (reply.done) throw new Error("sector recovery stopped before output");
    deepStrictEqual(JSON.parse(reply.value), [args, null]);
  } finally {
    clearTimeout(timer);
  }
}

propTest("C6 trial and rollback cuts preserve the 17-sector recovery boundary",
  property(sector(), length(), sector(), length(), (i, n, j, k) => trial([i, n, j, k]))
    .example([0, 0, 16, 4096]).example([16, 111, 0, 1])
    .example([16, 112, 16, 112]).example([16, 113, 16, 4095])
    .example([16, 4096, 16, 0]).example([9, 256, 3, 255]));
