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

test("Повторное открытие восстанавливает исходные продукты и разовые условия", () => {
  const saved = { ...items[0], mode: "preferences", input_products: ["рис"], description: "ужин",
    request_preferences: ["без жарки"], request_exclusions: ["молоко"],
    equipment: ["Плита"], request_context: "на двоих", difficulty: 4 };
  const request = library.requestFromRecipe(saved);
  assert.equal(request.mode, "preferences");
  assert.deepEqual(Array.from(request.products), ["рис"]);
  assert.equal(request.description, "ужин");
  assert.deepEqual(Array.from(request.exclusions), ["молоко"]);
  assert.deepEqual(Array.from(request.preferences), ["без жарки"]);
  assert.equal(request.request_context, "на двоих");
  assert.equal(request.difficulty, 4);
});

test("Старые рецепты без разовых условий читаются с пустыми списками", () => {
  const request = library.requestFromRecipe({ ...items[0], mode: "from_products" });
  assert.deepEqual(Array.from(request.products), []);
  assert.deepEqual(Array.from(request.exclusions), []);
  assert.equal(request.description, null);
});

test("Сложность результата не берётся из пожелания пользователя", () => {
  assert.equal(library.effectiveDifficulty({ ...items[0], difficulty: 5 }), null);
  assert.equal(library.effectiveDifficulty({ ...items[0], difficulty: 5, estimated_difficulty: 4 }), 4);
  assert.equal(library.effectiveDifficulty({ ...items[0], difficulty: 5, estimated_difficulty: 4, personal_difficulty: 2 }), 2);
  assert.equal(library.effectiveDifficulty({ ...items[0], estimated_difficulty: 4, personal_difficulty: null }), 4);
  assert.equal(library.effectiveDifficulty({ ...items[0], estimated_difficulty: 9 }), null);
  const request = library.requestFromRecipe({ ...items[0], mode: "from_products", difficulty: 5, estimated_difficulty: 4, personal_difficulty: 2 });
  assert.equal(request.difficulty, 5);
});

test("Повторная загрузка того же рецепта сохраняет квитанцию, новая версия её не наследует", () => {
  const previous = { ...items[0], presentation_receipt: "old-receipt" };
  assert.equal(library.retainPresentation({ ...items[0], presentation_receipt: null }, previous).presentation_receipt, "old-receipt");
  assert.equal(library.retainPresentation({ ...items[0], presentation_receipt: "fresh-receipt" }, previous).presentation_receipt, "fresh-receipt");
  assert.equal(library.retainPresentation(items[1], previous).presentation_receipt, undefined);
  assert.equal(library.retainPresentation({ ...items[0], id: null }, { ...previous, id: null }).presentation_receipt, undefined);
  assert.equal(library.retainPresentation(items[0], null).presentation_receipt, undefined);
});

test("Исходные условия включают обе численные границы пожелания", () => {
  const source = library.requestFromRecipe({ ...items[0], mode: "from_products", difficulty_min: 1, difficulty_max: 3 });
  assert.equal(source.difficulty_min, 1);
  assert.equal(source.difficulty_max, 3);
  assert.equal(source.difficulty, null);
});

test("Ответ разбора сохраняет распознанные продукты для последующей доработки без второго исходного текста", () => {
  const request = { mode: "from_products", products: [], products_text: "куриная грудка рис", exclusions: ["молоко"], description: null, preferences: [], difficulty: null, equipment: [], request_context: null };
  const result = library.requestAfterGeneration(request, { input_products: ["куриная грудка", "рис"] });
  assert.deepEqual(Array.from(result.products), ["куриная грудка", "рис"]);
  assert.equal("products_text" in result, false);
  assert.deepEqual(Array.from(result.exclusions), ["молоко"]);
  assert.equal(request.products_text, "куриная грудка рис");
});
