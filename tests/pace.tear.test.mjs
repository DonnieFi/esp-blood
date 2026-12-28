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
const script = fileURLToPath(new URL("./pace_property.py", import.meta.url));
const elf = process.env.FIRSTLIGHT_PACE_ELF ??
  fileURLToPath(new URL("../.local/supervised-pace/supervised.elf", import.meta.url));
const proof = JSON.parse(readFileSync(join(dirname(elf), "provenance.json"), "utf8"));
const sha = file => createHash("sha256").update(readFileSync(file)).digest("hex");
if (proof.probe !== "pace" || sha(elf) !== proof.sha256["supervised.elf"]) {
  throw new Error("Build the supervised pace ELF first");
}
for (const [path, expected] of Object.entries(proof.inputs)) {
  if (sha(new URL("../" + path, import.meta.url)) !== expected) {
    throw new Error("Rebuild supervised pace: stale " + path);
  }
}

propTest("Paced TX survives sample phase shifts and refuses a wrong divider",
  property(gen.int({ min: 0, max: 0x7fff_ffff }), seed => {
    execFileSync("python3", ["-B", script, elf, String(seed)], { stdio: "pipe", timeout: 8000 });
  }).example([0]).example([1]).example([496]).example([0x7fff_ffff]));
