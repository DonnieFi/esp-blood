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
const receiver = fileURLToPath(new URL("./dual_clock_property.py", import.meta.url));
const elf = process.env.FIRSTLIGHT_CLOCK_ELF ??
  fileURLToPath(new URL("../.local/supervised-clock/supervised.elf", import.meta.url));
const proof = JSON.parse(readFileSync(join(dirname(elf), "provenance.json"), "utf8"));
const sha = file => createHash("sha256").update(readFileSync(file)).digest("hex");
if (proof.probe !== "clock" || sha(elf) !== proof.sha256["supervised.elf"]) {
  throw new Error("Build the supervised clock ELF first");
}
for (const [path, expected] of Object.entries(proof.inputs)) {
  if (sha(new URL("../" + path, import.meta.url)) !== expected) {
    throw new Error("Rebuild supervised clock: stale " + path);
  }
}

propTest("Dual-clock bracket accepts the limit and refuses one tick beyond it",
  property(gen.int({ min: 0, max: 0x7fff_ffff }), seed => {
    execFileSync("python3", ["-B", receiver, elf, String(seed)], { stdio: "pipe", timeout: 5000 });
  }).example([0]).example([1]).example([32767]));
