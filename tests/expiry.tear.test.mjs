import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));
const local = name => fileURLToPath(new URL(name, import.meta.url));
const driver = local("./expiry_property.py");
const elf = process.env.FIRSTLIGHT_OWNED_ELF
  ?? local("../.local/supervised-owned-gate/supervised.elf");
const word = () => gen.int({ min: 0, max: 0xffffffff });

propTest("Blood LED refuses non-owner resets and unsafe RTC words with dirty SRAM",
  property(gen.int({ min: 0, max: 62 }), word(), word(), word(), (reason, noise, fill, state) => {
    const args = [reason === 0 ? 0 : reason + 1, noise, fill, state];
    execFileSync("python3", ["-B", driver, elf, ...args.map(String)],
      { stdio: "pipe", timeout: 10000 });
  }).example([0, 0, 0, 0]).example([8, 0, 0x5a5a5a5a, 0x13214])
    .example([15, 0xffffffff, 0xa5a5a5a5, 0x12214])
    .example([32, 0x80000000, 0xffffffff, 0x12214])
    .example([62, 0, 0xffffffff, 0xffffffff]));
