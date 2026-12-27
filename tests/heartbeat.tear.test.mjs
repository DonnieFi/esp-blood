import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const resolve = createRequire(process.env.TEAR_ROOT
  ? process.env.TEAR_ROOT + "/package.json" : import.meta.url).resolve;
const { gen, property } = await import(resolve("@anomaly/tear/pbt"));
const { propTest } = await import(resolve("@anomaly/tear/pbt/node"));

const checker = fileURLToPath(new URL("../tooling/check-heartbeats.py", import.meta.url));
const pair = ["BLUECHECK BLOOD C6 160 A", "BLUECHECK BLOOD C6 160 B"];
const markers = Array.from({ length: 6 }, () => pair).flat();

function read(lines, sep) {
  return execFileSync("python3", [checker], {
    input: lines.join(sep) + sep, encoding: "utf8", stdio: "pipe",
  });
}

propTest("USB capture tolerates boot noise but not a missing or corrupted marker",
  property(gen.int({ min: 0, max: 11 }), gen.constantFrom("\n", "\r\n"),
    gen.constantFrom("missing", "extra", "clock", "swapped"), (index, sep, defect) => {
      const lines = ["ROM boot", ...markers];
      assert.match(read(lines, sep), /12\/12/);
      const at = index + 1;
      if (defect === "missing") lines.splice(at, 1);
      if (defect === "extra") lines.push(pair[0]);
      if (defect === "clock") lines[at] = "BLUECHECK CLOCK OTHER";
      if (defect === "swapped") lines[at] = pair[1 - index % 2];
      assert.throws(() => read(lines, sep), { status: 1 });
    }));
