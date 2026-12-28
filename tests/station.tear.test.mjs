import { execFileSync } from "node:child_process";
import { dirname } from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));
const local = name => fileURLToPath(new URL(name, import.meta.url));
const driver = local("./station_property.py");
const elf = process.env.FIRSTLIGHT_STATION_ELF ?? local("../.local/station/net.elf");
const net = process.env.FIRSTLIGHT_NETWORK_ELF ?? local("../.local/network/net.elf");
const run = args => execFileSync("python3", ["-B", ...args], { stdio: "pipe", timeout: 10000 });
run([local("./station_contract.py"), dirname(net), dirname(elf)]);

propTest("Station retires an unanswered lease before polling the expired address",
  property(gen.int({ min: 1, max: 4294000 }), gen.int({ min: 2, max: 65535 }),
    gen.int({ min: -2, max: 2 }), (seconds, start, delta) => {
      run([driver, elf, String(seconds), String(start), String(delta)]);
    }).example([1, 2, -1]).example([119, 200, 0]).example([120, 400, 1])
      .example([4294000, 65535, -1]).example([4294000, 65535, 0]));
