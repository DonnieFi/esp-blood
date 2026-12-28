import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));
const local = name => fileURLToPath(new URL(name, import.meta.url));
const driver = local("./inherited_property.py");
const elf = process.env.FIRSTLIGHT_INHERITED_ELF
  ?? local("../.local/supervised-inherited-gate/supervised.elf");
const upTo = max => gen.int({ min: 0, max });

propTest("Passive boot distinguishes selector noise from a required-bit fault on either pass",
  property(upTo(3), upTo(3), upTo(0xffffffff), upTo(46), upTo(1), (first, second, noise, position, pass) => {
    const values = [first, second, noise, position, pass];
    execFileSync("python3", ["-B", driver, elf, ...values.map(String)],
      { stdio: "pipe", timeout: 10000 });
  }).example([0, 0, 0, 0, 0]).example([3, 3, 0xffffffff, 46, 1])
    .example([0, 1, 0xffff, 21, 1]).example([1, 2, 1, 36, 0]));
