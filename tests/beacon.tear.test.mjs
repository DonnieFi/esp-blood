import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));
const local = name => fileURLToPath(new URL(name, import.meta.url));
const driver = local("./beacon_property.py");
const elf = process.env.FIRSTLIGHT_BEACON_ELF
  ?? local("../.local/supervised-beacon-gate/supervised.elf");
const upTo = max => gen.int({ min: 0, max });

let prefix = property(upTo(1), upTo(0xffffffff), upTo(6), upTo(3), upTo(31),
  (flag, noise, cursor, field, bit) => {
    const values = [flag, noise, cursor, field, bit];
    execFileSync("python3", ["-B", driver, elf, ...values.map(String)],
      { stdio: "pipe", timeout: 10000 });
  });
for (let cursor = 0; cursor <= 6; cursor++) {
  prefix = prefix.example([0, 0, cursor, 2, 15]).example([1, 0xffffffff, cursor, 3, 1]);
}
propTest("Blood beacon stops before a dirty byte or flush despite unrelated bits", prefix);
