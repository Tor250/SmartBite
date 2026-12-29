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

function option(id, title, names, extras = {}) {
  return {...meal(id, names.map(name => ({name, quantity:"100 г"}))), title, ...extras};
}
const picks = [
  option(31,"Каша",["рис","молоко","вода"]),
  option(32,"Запеканка",["рис","молоко","яйцо","яйцо"]),
  option(33,"Салат",["свёкла","лук"]),
  option(34,"САЛАТ ",["свёкла","лук"]),
  option(35,"Кофе",["кофе"]),
  option(36,"Чужой запас",["лук","рис","молоко"],{availability:"blocked"}),
  option(37,"Убран",["лук","рис","молоко"],{is_saved:false}),
];

test("Предлагаем разные ужины: сначала покрытие новых продуктов, затем минимум остальных", () => {
  const plan = choices => menu.planThree(2, [], new Map(), choices, ["рис","молоко","свекла"]);
  const draft = plan(picks);
  assert.deepEqual(plain(draft.map(p=>[p.entry.slot,p.dish.id,p.other])), [[2,31,0],[5,33,1],[8,32,1]]);
  assert.deepEqual(plain(plan(picks.slice().reverse())), plain(draft));
  assert.deepEqual(plain(draft[1].hits), ["свекла"]);
  assert.ok(draft.every(p=>!p.entry.done && p.entry.batches === 1));
});

test("Не трогаем занятые дни, не повторяем уже запланированное, не переносим за воскресенье", () => {
  const rows = Object.freeze([Object.freeze({...first,id:33,slot:16,done:true})]);
  const books = new Map([[33,picks[2]]]);
  const preview = menu.planThree(13,rows,books,picks,["свёкла","рис"]);
  assert.deepEqual(plain(preview.map(p=>[p.entry.slot,p.dish.id])), [[13,31],[19,32]]);
  assert.equal(books.size,1);
  assert.deepEqual(plain(menu.planThree(21,rows,books,picks,["рис"])),[]);
  assert.equal(menu.planThree(20,[],books,picks,["рис"]).length,1);
});

test("Без прямых совпадений, с одной водой и с закрытым рецептом совпадения не выдумываем", () => {
  const invalid = option(51,"Закрыто",["банан"],{availability:"check_unavailable"});
  const all = [...picks, invalid];
  for (const stock of [["банан"], [], ["вода"], ["рисовая мука"]]) {
    assert.equal(menu.planThree(0,[],new Map(),all,stock).length,0);
  }
  assert.ok(menu.pantryChoices(all).every(([key])=>!["банан","вода"].includes(key)));
  assert.equal(menu.pantryChoices(all).filter(([key])=>key==="яйцо").length,1);
});
