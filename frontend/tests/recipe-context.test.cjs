const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");

const source = readFileSync(path.join(__dirname, "../app/recipe-context.ts"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
const exportsForTest = {};
vm.runInNewContext(compiled, { exports: exportsForTest });
const read = (...args) => JSON.parse(JSON.stringify(exportsForTest.readRecipeContext(...args)));

test("Пожелание читается отдельно от сохранённого диапазона сложности", () => {
  assert.deepEqual(read("на двоих Сложность приготовления: от легко до средне."), { text: "на двоих", min: 1, max: 3 });
});

test("Старая одиночная сложность восстанавливается без служебного текста", () => {
  assert.deepEqual(read("без острого", 4), { text: "без острого", min: 2, max: 2 });
  assert.deepEqual(read(null), { text: "", min: 1, max: 5 });
});

test("Повторное открытие не накапливает описание диапазона", () => {
  const value = "Сложность приготовления: от легко до сложно. Сложность приготовления: от средне до сложно.";
  assert.deepEqual(read(value), { text: "", min: 3, max: 5 });
});
