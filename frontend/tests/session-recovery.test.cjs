const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function load(file, dependencies = {}) {
  const output = ts.transpileModule(readFileSync(path.join(__dirname, "../app", file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(output, { exports, URL, URLSearchParams, require: name => dependencies[name] ?? require(name) });
  return exports;
}
const library = load("recipe-library.ts"), filters = load("library-filters.ts");
const helper = load("session-recovery.ts", { "./recipe-library": library, "./library-filters": filters });
const recipe = { id: null, mode: "from_products", title: "Рис", ingredients: [{ name: "рис", quantity: "100 г" }],
  steps: [{ instruction: "Сварите рис." }], missing_products: [], preparation_time_minutes: 20,
  is_saved: false, presentation_receipt: "synthetic-receipt", review_status: "passed", generator: "ai" };
const source = { mode: "from_products", products: ["рис"], preferences: [], exclusions: [], equipment: [] };

test("Возврат сохраняет разрешённые фильтры и не переносит секретные или внешние адреса", () => {
  assert.equal(helper.recoveryRoute("/favorites", "q=рис&page=2&token=secret"), "/favorites?q=%D1%80%D0%B8%D1%81&page=2");
  assert.equal(helper.recoveryRoute("/recipes/41", "return_to=" + encodeURIComponent("/history?q=рис") + "&token=secret"), "/recipes/41?return_to=" + encodeURIComponent("/history?q=%D1%80%D0%B8%D1%81"));
  for (const value of ["//evil.test/history", "https://evil.test/history", "/recipes/../profile", "/unknown"]) {
    assert.equal(helper.recoveryRoute(value, ""), "/");
  }
  assert.equal(helper.recoveryRoute("/", "edit=request", true), "/?edit=request");
  assert.equal(helper.recoveryRoute("/profile", "token=secret"), "/profile");
});

test("Проверка временного рецепта не меняет тело импорта и не создаёт новую квитанцию показа", () => {
  const result = helper.checkedRecoveryRecipe(recipe, source, { valid: true });
  assert.equal(library.recipeImportBody(result, source), library.recipeImportBody(recipe, source));
  assert.equal(result.presentation_receipt, null); assert.equal(result.review_status, "not_requested");
  assert.equal(result.id, null); assert.equal(result.is_saved, false);
  for (const value of [null, {}, { valid: false }, { valid: 1 }, { valid: "true" }]) assert.throws(() => helper.checkedRecoveryRecipe(recipe, source, value));
});

test("Сохранённый рецепт не заменяется другим ID или недоступным содержимым", () => {
  const original = { ...recipe, id: 41, is_saved: true };
  assert.equal(helper.checkedRecoveryRecipe(original, source, original).id, 41);
  for (const value of [null, { ...original, id: 42 }, { ...original, availability: "blocked" },
    { ...original, availability: "check_unavailable" }, { ...original, steps: [] }]) {
    assert.throws(() => helper.checkedRecoveryRecipe(original, source, value));
  }
});

test("Снимок памяти не разделяет изменяемые объекты и ограничен по размеру", () => {
  const value = { owner: "reader@example.test", route: "/", recipe, source, draft: null, editReturn: null, notes: helper.EMPTY_RECOVERY_NOTES };
  const result = helper.copyRecovery(value);
  assert.notEqual(result.recipe, recipe); assert.notEqual(result.source, source);
  assert.throws(() => helper.copyRecovery({ ...value, owner: "" }));
  assert.throws(() => helper.copyRecovery({ ...value, route: "x".repeat(200001) }));
});

function walk(node) {
  if (Array.isArray(node)) return node.flatMap(walk);
  return React.isValidElement(node) ? [node, ...walk(node.props.children)] : [];
}

test("Редактор профиля публикует сырой ввод и принимает восстановленный черновик без сохранения", () => {
  const slots = [], effects = [], published = []; let cursor = 0, saves = 0;
  const hooks = { ...React, useState(initial) {
    const i = cursor++; if (!slots[i]) slots[i] = { value: typeof initial === "function" ? initial() : initial };
    return [slots[i].value, value => { slots[i].value = typeof value === "function" ? value(slots[i].value) : value; }];
  }, useEffect(callback) { cursor++; effects.push(callback); } };
  const module = load("ProfilePage.tsx", { react: hooks }), Component = module.default;
  const original = { ...module.EMPTY_PROFILE, email: "reader@example.test" };
  const recovered = { draft: { ...original, save_history: false }, texts: { preferences: "Локальный вкус", food_restrictions: "арахис", medications: "PRIVATE_RAW" } };
  const props = { profile: original, recoveredDraft: recovered, providers: [], healthContextAvailable: false,
    loading: false, onSave: async () => { saves++; }, onDelete: async () => {}, onLogout() {}, onDraftChange: value => published.push(value) };
  cursor = 0; Component(props); for (const effect of effects.splice(0)) effect();
  cursor = 0; const tree = Component(props);
  const field = walk(tree).find(node => node.props.id === "profile-food-restrictions");
  assert.equal(field.props.value, "арахис");
  field.props.onChange({ target: { value: "сырой незавершённый ввод," } });
  assert.equal(published.at(-1).texts.food_restrictions, "сырой незавершённый ввод,");
  assert.equal(published.at(-1).texts.medications, "PRIVATE_RAW");
  assert.equal(saves, 0); assert.match(renderToStaticMarkup(tree), /профиль в аккаунте пока не изменён/);
});
