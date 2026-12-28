const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const code = ts.transpileModule(readFileSync(path.join(__dirname, "../app/exclusion-reference.ts"), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
const reference = {};
vm.runInNewContext(code, { exports: reference });
const rows = [
  { name: "молоко", aliases: ["молоко", "молока"], also_excludes: ["йогурт", "греческий йогурт"] },
  { name: "йогурт", aliases: ["йогурт", "йогурта"], also_excludes: ["греческий йогурт"] },
  { name: "греческий йогурт", aliases: ["греческий йогурт", "греческого йогурта"], also_excludes: [] },
  { name: "лосось", aliases: ["лосось", "сёмга"], also_excludes: [] },
];
const payload = () => ({ schema_version: 1, total: rows.length, items: structuredClone(rows) });

test("Справочник копирует только разрешённые поля и не меняет исходный ответ", () => {
  const input = payload(); input.private_profile = "PRIVATE_SYNTHETIC_PROFILE";
  input.items[0].email = "PRIVATE_SYNTHETIC_ADDRESS";
  const result = reference.readExclusionReference(input);
  assert.deepEqual(Object.keys(result), ["schema_version", "total", "items"]);
  assert.deepEqual(Array.from(Object.keys(result.items[0])), ["name", "aliases", "also_excludes"]);
  assert.equal(JSON.stringify(result).includes("PRIVATE_SYNTHETIC"), false);
  result.items[0].aliases.push("Локальная правка");
  assert.equal(input.items[0].aliases.includes("Локальная правка"), false);
});

test("Поиск понимает регистр, ё и явные словоформы; показывает охват общего запрета", () => {
  const items = reference.readExclusionReference(payload()).items;
  const names = (query) => Array.from(reference.findExclusions(items, query), (row) => row.name);
  assert.deepEqual(names(" МОЛОКА "), ["молоко"]);
  assert.deepEqual(names("СЕМГА"), ["лосось"]);
  assert.deepEqual(names("греческий"), ["молоко", "йогурт", "греческий йогурт"]);
  assert.deepEqual(names("греческого    йогурта"), ["греческий йогурт"]);
  assert.deepEqual(names("диабет"), []);
  assert.equal(names("").length, rows.length);
  assert.equal(JSON.stringify(items), JSON.stringify(rows));
});

test("Повреждённые версии, счётчики, имена и группы не принимаются частично", () => {
  const malformed = [null, [], {}, { ...payload(), schema_version: 2 }, { ...payload(), total: "4" },
    { ...payload(), total: 0 }, { ...payload(), items: [] }, { ...payload(), total: 99 }];
  for (const change of [
    (value) => { value.items[0].name = ""; },
    (value) => { value.items[0].aliases = []; },
    (value) => { value.items[0].aliases = ["Другое имя"]; },
    (value) => { value.items[0].also_excludes = ["неизвестная группа"]; },
    (value) => { value.items[0].also_excludes = ["молоко"]; },
    (value) => { value.items[0].aliases = ["молоко", "молоко"]; },
    (value) => { value.items[1].name = "молоко"; value.items[1].aliases = ["молоко"]; },
  ]) { const input = payload(); change(input); malformed.push(input); }
  for (const input of malformed) assert.throws(() => reference.readExclusionReference(input));
});

test("Расширенный словарь доступен целиком, но размер ответа по-прежнему ограничен", () => {
  const large = (count) => ({
    schema_version: 1, total: count,
    items: Array.from({ length: count }, (_, n) => ({
      name: "Продукт " + n, aliases: ["Продукт " + n, "Вариант " + n], also_excludes: [],
    })),
  });
  const result = reference.readExclusionReference(large(512));
  assert.equal(result.items.length, 512);
  assert.equal(reference.findExclusions(result.items, "вариант 511")[0].name, "Продукт 511");
  assert.throws(() => reference.readExclusionReference(large(513)));
});
