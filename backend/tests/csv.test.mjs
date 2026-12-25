import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

const src = fs.readFileSync(new URL("../../public/app.js", import.meta.url), "utf8");
const match = src.match(/function csvCell\([\s\S]*?\n\}/);
assert.ok(match, "csvCell helper must exist in public/app.js");
const csvCell = new Function(`${match[0]}; return csvCell;`)();

test("csvCell neutralizes formula triggers, control chars and Unicode prefixes", () => {
  const cases = [
    ["=SUM(A1)", "'=SUM(A1)"],
    ["  =1+1", "'  =1+1"],
    ["\t+cmd", "'\t+cmd"],
    ["\r-1", "'\r-1"],
    ["\n@foo", "'\n@foo"],
    ["\ufeff=1+1", "'\ufeff=1+1"],
    ["\u200b＝1+1", "'\u200b＝1+1"],
    ["\u202e+1", "'\u202e+1"],
    ["\u000b=1+1", "'\u000b=1+1"],
    ["\u000c@a", "'\u000c@a"],
    ["\x00=1", "'=1"],
    ['normal, "quoted"\nline2', 'normal, ""quoted""\nline2'],
    [42, "42"],
    ["Hello 世界", "Hello 世界"],
    ["safe-value", "safe-value"],
    ["Plain text = 1", "Plain text = 1"],
  ];
  for (const [input, expected] of cases) {
    assert.equal(csvCell(input), `"${expected}"`, `input=${JSON.stringify(input)}`);
  }
});
