const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const source = readFileSync(path.join(__dirname, "../app/nutrition-choices.ts"), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
const choices = {};
vm.runInNewContext(compiled, { exports: choices });
const foods = [
  { id: "beef", name: "Говяжья вырезка", search_terms: ["мясо", "говядина"] },
  { id: "pork", name: "Свиная вырезка", search_terms: ["мясо", "свинина"] },
  { id: "rice", name: "Рис варёный", search_terms: ["рис отварной"] },
];
const ids = (values) => Array.from(values, (food) => food.id);

test("Общее название находит варианты, не выбирая их автоматически", () => {
  assert.deepEqual(ids(choices.filterFoods(foods, "  МЯСО  ", null)), ["beef", "pork"]);
  assert.deepEqual(ids(choices.filterFoods(foods, "отварной", null)), ["rice"]);
  assert.deepEqual(ids(choices.filterFoods(foods, "рис вареный", null)), ["rice"]);
  assert.deepEqual(ids(choices.filterFoods(foods, "нет такого", null)), []);
});
test("Поиск сохраняет явно выбранный продукт и поддерживает прежний ответ без поисковых слов", () => {
  const values = [...foods, { id: "off:1", name: "Этикетка" }];
  assert.deepEqual(ids(choices.filterFoods(values, "свинина", "off:1")), ["pork", "off:1"]);
  assert.deepEqual(ids(choices.filterFoods(values, "этикетка", null)), ["off:1"]);
});
test("Кандидаты имеют порядок сервера, неизвестные и повторные ID пропускаются", () => {
  assert.deepEqual(ids(choices.candidateFoods(foods, ["pork", "missing", "beef", "pork"])), ["pork", "beef"]);
  assert.deepEqual(ids(choices.candidateFoods(foods, [])), []);
  assert.equal(foods[0].id, "beef");
});
test("Поздний ответ по прежнему рецепту не меняет новый продукт и индикатор", async () => {
  let resolve, version = 1;
  const trace = [];
  const task = choices.currentProductLookup(() => new Promise((done) => { resolve = done; }), () => version === 1,
    (food) => trace.push(food.id), () => trace.push("error"), () => trace.push("finished"));
  version = 2;
  resolve({ id: "old" });
  await task;
  assert.deepEqual(trace, []);
});
test("Поздняя ошибка не заменяет состояние нового рецепта", async () => {
  let reject, current = true;
  const trace = [];
  const task = choices.currentProductLookup(() => new Promise((_done, fail) => { reject = fail; }), () => current,
    () => trace.push("applied"), () => trace.push("error"), () => trace.push("finished"));
  current = false; reject(Error("synthetic"));
  await task;
  assert.deepEqual(trace, []);
});
test("Текущий поиск применяет продукт или ошибку и завершает индикатор", async () => {
  const trace = [];
  await choices.currentProductLookup(async () => ({ id: "current" }), () => true,
    (food) => trace.push(food.id), () => trace.push("error"), () => trace.push("finished"));
  await choices.currentProductLookup(async () => { throw Error("synthetic"); }, () => true,
    () => trace.push("unexpected"), () => trace.push("error"), () => trace.push("finished"));
  assert.deepEqual(trace, ["current", "finished", "error", "finished"]);
});

test("Точная группа сыр не совпадает с сырой, обычный поиск риса сохраняет оба состояния", () => {
  const values = [
    { id: "raw", name: "Рис сырой", search_terms: ["рис"] },
    { id: "cooked", name: "Рис варёный", search_terms: ["рис отварной"] },
    { id: "cheese", name: "Моцарелла", search_terms: ["сыр"], clarification_terms: ["сыр"] },
  ];
  assert.deepEqual(ids(choices.filterFoods(values, "сыр", null)), ["cheese"]);
  assert.deepEqual(ids(choices.filterFoods(values, "рис", null)), ["raw", "cooked"]);
});
