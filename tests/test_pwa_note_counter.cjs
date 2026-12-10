const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");
const vm = require("node:vm");

const source = readFileSync("src/shift_manager/pwa/shell.js", "utf8");
const start = source.indexOf("const isDjangoWhitespace =");
const end = source.indexOf("const description = new Set", start);
assert.ok(start >= 0 && end > start);
const context = {};
vm.runInNewContext(
  `${source.slice(start, end)}\nglobalThis.countDjangoStrippedCharacters = countDjangoStrippedCharacters;`,
  context,
);
const count = context.countDjangoStrippedCharacters;

test("note counter matches Django whitespace at U+0085 and U+FEFF boundaries", () => {
  const next = "x".repeat(500);
  assert.equal(count(`${next}\u0085`), 500);
  assert.equal(count(`\u0085${next}`), 500);
  assert.equal(count(`${next}\uFEFF`), 501);
  assert.equal(count(`\uFEFF${next}`), 501);
});
