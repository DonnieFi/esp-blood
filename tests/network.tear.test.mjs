import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));
const driver = fileURLToPath(new URL("./network_contract.py", import.meta.url));
const elf = process.env.FIRSTLIGHT_NETWORK_ELF ??
  fileURLToPath(new URL("../.local/network/net.elf", import.meta.url));
// Also reject a stale proof, not just a missing test fixture.
execFileSync("python3", ["-B", driver, elf], { stdio: "pipe", timeout: 10000 });

propTest("Blood RV32 copy and fill preserve guards and the ILP32 ABI",
  property(gen.int({ min: 0, max: 4096 }), gen.int({ min: 0, max: 0x7fff_ffff }),
    (length, seed) => {
      execFileSync("python3", ["-B", driver, elf, String(length), String(seed)],
        { stdio: "pipe", timeout: 5000 });
    }).example([0, 0]).example([17, 0x5eadbe81]).example([1536, 1]).example([4096, 0x7fff_ffff]));
