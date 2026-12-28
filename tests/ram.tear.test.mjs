import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));
const driver = fileURLToPath(new URL("./ram_property.py", import.meta.url));

propTest("SRAM capsule admits only bounded halfwords tied to reviewed bytes",
  property(gen.int({ min: 0, max: 0xc002 }), gen.int({ min: 0, max: 0x7fff_ffff }),
    (length, seed) => {
      execFileSync("python3", ["-B", driver, String(length), String(seed)],
        { stdio: "pipe", timeout: 5000 });
    })
    .example([0, 0]).example([1, 0]).example([2, 0]).example([1294, 1])
    .example([32698, 2]).example([32700, 3]).example([32702, 4]).example([49152, 5]));
