const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");

const source = readFileSync(path.join(__dirname, "../app/recipe-library.ts"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;
const library = {};
vm.runInNewContext(compiled, { exports: library });
const items = [
  { id: 2, title: "Рис с томатом", is_saved: false, ingredients: [{ name: "рис" }, { name: "томат" }] },
  { id: 1, title: "Картофель с луком", is_saved: true, ingredients: [{ name: "картофель" }, { name: "лук" }] },
];
const ids = (values) => Array.from(values, (item) => item.id);

test("Книга показывает сохранённые, история — все рецепты в прежнем порядке", () => {
  assert.deepEqual(ids(library.filterRecipes(items, "saved", "")), [1]);
  assert.deepEqual(ids(library.filterRecipes(items, "all", "")), [2, 1]);
});

test("Поиск находит название и ингредиенты без учёта регистра и краевых пробелов", () => {
  assert.deepEqual(ids(library.filterRecipes(items, "all", "  ТОмАт  ")), [2]);
  assert.deepEqual(ids(library.filterRecipes(items, "saved", "ЛУК")), [1]);
  assert.deepEqual(ids(library.filterRecipes(items, "all", "грибы")), []);
});

test("Поиск по книге не показывает несохранённый рецепт", () => {
  assert.deepEqual(ids(library.filterRecipes(items, "saved", "томат")), []);
});

test("Сохранение и оценка обновляют рецепт без дублей и потери порядка", () => {
  const updated = { ...items[1], liked: true, review: "Приготовлю ещё" };
  const result = library.updateHistory(items, updated);
  assert.deepEqual(ids(result), [2, 1]);
  assert.equal(result[1].review, "Приготовлю ещё");
  assert.equal(items[1].review, undefined);
});

test("Новый рецепт добавляется в начало истории", () => {
  const result = library.updateHistory(items, { id: 3, title: "Суп", is_saved: false, ingredients: [] });
  assert.deepEqual(ids(result), [3, 2, 1]);
  assert.deepEqual(ids(items), [2, 1]);
});
