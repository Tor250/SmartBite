const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");
function load(file, deps = {}, globals = {}) {
  const js = ts.transpileModule(readFileSync(path.resolve(__dirname, "../app", file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(js, { exports, ...globals, require: name => deps[name] ?? require(name) });
  return exports;
}
const library = load("recipe-library.ts");
const menu = load("week-menu.ts", { "./recipe-library": library });
const first = { id: 11, slot: 0, batches: 1, done: false };
const second = { id: 12, slot: 1, batches: 2, done: false };
const meal = (id, ingredients) => ({ id, ingredients, is_saved: true, availability: "available" });
const plain = x => JSON.parse(JSON.stringify(x));

test("Текущая неделя определяется по местной дате и проходит через Новый год", () => {
  const week = menu.monday(new Date(2027, 0, 3, 0, 1));
  assert.equal(week, "2026-12-28");
  assert.equal(menu.slotLabel(week, 20), "03.01 · Ужин");
  assert.equal(menu.shift(week, 7), "2027-01-04");
  assert.equal(menu.shift("2028-03-01", -1), "2028-02-29");
});

test("Заменить блюдо можно явно, перенос на занятое место ничего не стирает", () => {
  const rows = [first, second];
  assert.equal(menu.place(rows, { ...first, slot: 1 }, 0), rows);
  assert.deepEqual(plain(menu.place(rows, { ...first, slot: 4 }, 0)), [second, { ...first, slot: 4 }]);
  assert.deepEqual(plain(menu.place(rows, { ...first, id: 5 })), [{ ...first, id: 5 }, second]);
});

test("Читаем только номера, количество и отметки; повреждённый план не затираем", () => {
  assert.deepEqual(plain(menu.readWeek(JSON.stringify([{ ...first, title: "старый текст" }]))), [first]);
  for (const raw of ["bad", "null", [first, first], [{ ...first, id: -1 }], [{ ...first, slot: 21 }],
    [{ ...first, batches: 1.1 }], [{ ...first, done: 1 }]]) {
    assert.equal(menu.readWeek(typeof raw === "string" ? raw : JSON.stringify(raw)), null);
  }
});

test("Объединяются только одинаковые названия и совместимые единицы", () => {
  const dishes = new Map([
    [11, meal(11, [{ name: "Рис", quantity: "0,5 кг" }, { name: "вода", quantity: "1 л" }])],
    [12, meal(12, [{ name: "рис", quantity: "125 г" }, { name: "Вода", quantity: "200 мл" },
      { name: "рис", quantity: "15 мл" }, { name: "рис сухой", quantity: "40 г" }, { name: "соль", quantity: "по вкусу" }])],
  ]);
  assert.deepEqual(plain(menu.groceries([first, second], dishes).items), [
    { name: "соль", quantity: "по вкусу × 2" }, { name: "Рис", quantity: "750 г" },
    { name: "вода", quantity: "1400 мл" }, { name: "рис", quantity: "30 мл" },
    { name: "рис сухой", quantity: "80 г" },
  ]);
});

test("Заблокированная запись, удалённое и приготовленное не попадают в покупки", () => {
  for (const change of [{ availability: "blocked" }, { availability: "check_unavailable" }, { is_saved: false }]) {
    const item = meal(11, [{ name: "запрещённое", quantity: "20 г" }]);
    const dishes = new Map([[11, { ...item, ...change }], [12, item]]);
    assert.deepEqual(plain(menu.groceries([first, { ...second, done: true }], dishes)), { items: [], unavailable: 1 });
  }
});
