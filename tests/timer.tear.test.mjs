import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));

const receiver = fileURLToPath(new URL("./timer_property.py", import.meta.url));
const elf = process.env.FIRSTLIGHT_TIMER_ELF ??
  fileURLToPath(new URL("../.local/standalone-timer/standalone.elf", import.meta.url));
const proof = JSON.parse(readFileSync(join(dirname(elf), "provenance.json"), "utf8"));
const sha = file => createHash("sha256").update(readFileSync(file)).digest("hex");
if (proof.boot_mode !== "timer" || sha(elf) !== proof.sha256["standalone.elf"]) {
  throw new Error("Build the timer ELF first; see docs/firstlight/timer.md");
}
for (const [path, expected] of Object.entries(proof.inputs)) {
  if (sha(new URL("../" + path, import.meta.url)) !== expected) {
    throw new Error("Rebuild First Light: stale " + path);
  }
}

const step = gen.int({ min: 1, max: 16000 });
propTest("SYSTIMER accepts bounded progress but rejects a hidden low-word rollover",
  property(gen.int({ min: 0, max: 0xfffff }), gen.int({ min: 0, max: 0xffff_ffff }),
    step, step, gen.int({ min: 1, max: 2 }), gen.int({ min: 1, max: 0xfffff }),
    (high, low, first, second, index, wraps) => {
      const args = [high, low, first, second, index, wraps].map(String);
      execFileSync("python3", ["-B", receiver, elf, ...args], { stdio: "pipe", timeout: 5000 });
    }).example([0xfffff, 0xffff_ffff, 1, 16000, 2, 1]));
