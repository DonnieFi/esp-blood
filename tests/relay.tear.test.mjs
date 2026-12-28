import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));
const local = name => fileURLToPath(new URL(name, import.meta.url));
const driver = local("./relay_property.py");
const stage = process.env.FIRSTLIGHT_RELAY_ELF ?? local("../.local/relay-gate/relay.elf");
const app = process.env.FIRSTLIGHT_INHERITED_ELF
  ?? local("../.local/supervised-inherited-gate/supervised.elf");
const upTo = max => gen.int({ min: 0, max });

let race = property(upTo(324), upTo(323), upTo(31), (done, word, bit) => {
  execFileSync("python3", ["-B", driver, stage, app, String(done), String(word), String(bit)],
    { stdio: "pipe", timeout: 10000 });
}).example([0, 0, 0]).example([1, 0, 31]).example([162, 161, 8]).example([162, 162, 7]);
for (let bit = 16; bit < 32; bit++) {
  race = race.example([323, 323, bit]).example([324, 323, bit]);
}
propTest("Blood relay distinguishes source drift on either side of the copy cursor", race);
