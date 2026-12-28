import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));

const receiver = fileURLToPath(new URL("./guard_property.py", import.meta.url));
const elf = process.env.FIRSTLIGHT_ELF ??
  fileURLToPath(new URL("../.local/standalone-guard/standalone.elf", import.meta.url));
if (!existsSync(elf)) throw new Error("Build the guarded ELF first; see docs/firstlight/standalone.md");

// The simulator must exercise the current sources, not a stale known-good ELF.
const proof = JSON.parse(readFileSync(join(dirname(elf), "provenance.json"), "utf8"));
const sha = file => createHash("sha256").update(readFileSync(file)).digest("hex");
if (sha(elf) !== proof.sha256["standalone.elf"]) throw new Error("ELF digest mismatch");
for (const [path, expected] of Object.entries(proof.inputs)) {
  if (sha(new URL("../" + path, import.meta.url)) !== expected) {
    throw new Error("Rebuild First Light: stale " + path);
  }
}

const word = gen.int({ min: 0, max: 0xffff_ffff });
propTest("BOOT accepts unrelated bits but refuses a single unsafe bit before writing",
  property(word, gen.int({ min: 0, max: 0x1ff }), gen.int({ min: 0, max: 0xfff }),
    gen.int({ min: 0, max: 7 }), (enable, route, pad, bit) => {
      execFileSync("python3", ["-B", receiver, elf, enable, route, pad, bit].map(String),
        { stdio: "pipe", timeout: 5000 });
    }).example([0, 0, 0, 0]));
