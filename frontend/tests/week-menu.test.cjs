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

function portion(id, ...amounts) {
  return { ...meal(id, amounts.map(quantity => ({ name: "Творог", quantity }))), title: "Блюдо " + id };
}

test("400 г не расходуются дважды: выбираем 250 + 150 г, а не одно блюдо на всю пачку", () => {
  const dishes = [portion(1, "400 г"), portion(2, "0,25 кг"), portion(3, "100 г", "50 г"), portion(4,"10 г")];
  const { free, error } = menu.remainingStock(["творог"], new Map([["творог", "0,4 кг"]]), [], new Map());
  assert.equal(error, "");
  const draft = choices => menu.planThree(2, [], new Map(), choices, ["творог"], free);
  const items = draft(dishes);
  assert.deepEqual(plain(items.map(p => p.entry.id)), [2,3]);
  assert.deepEqual(plain(items[0].balances), ["творог: нужно 250 г, останется 150 г"]);
  assert.deepEqual(plain(items[1].balances), ["творог: нужно 150 г, останется 0 г"]);
  assert.deepEqual(plain(draft(dishes.slice().reverse())), plain(items));
  assert.equal(free.get("творог").milli, 400000);
});

test("Сначала резерв на уже запланированное число целых блюд, кроме приготовленного", () => {
  const book = new Map([[11, portion(11, "100 г")]]);
  const rows = [{ ...first, batches: 2 }, { ...second, done:true }];
  const stock = raw => menu.remainingStock(["творог"], new Map([["творог", raw]]), rows, book);
  const { free } = stock("300 г");
  assert.equal(free.get("творог").milli, 100000);
  const draft = menu.planThree(0,rows,book,[portion(3,"100 г"),portion(4,"200 г")],["творог"],free);
  assert.deepEqual(plain(draft.map(p=>[p.entry.slot,p.dish.id])), [[3,3]]);
  assert.ok(stock("199 г").error);
  assert.ok(stock("1 л").error);
  rows[1].done = false;
  assert.ok(stock("3 кг").error);
  assert.equal(stock("").error,"");
});

test("Масса, объём и штуки не подменяют друг друга, ложки и пропуски не нули", () => {
  const stock = raw => menu.remainingStock(["творог"], new Map([["творог", raw]]), [], new Map());
  const choices = ["100 мл", "1 шт.", null, "пара ложек", "0 г", "21 г", "0,020 кг"].map((q,i) => portion(i+1,q));
  const result = menu.planThree(0, [], new Map(), choices, ["творог"],stock("20 г").free);
  assert.deepEqual(plain(result.map(p => p.entry.id)), [7]);
  for (const raw of ["0 г","-3 кг","0.0001 кг","2", "100 г молока"]) assert.ok(stock(raw).error);
  assert.equal(stock("1,2 л").free.get("творог").milli,1200000);
});

test("Отказ по второму продукту не списывает первый, занятые и пропущенные дни не возвращаются", () => {
  const a = portion(15, "40 г");
  a.ingredients.push({name:"яйцо",quantity:"3 шт."});
  const b = portion(16, "40 г");
  b.ingredients.push({name:"яйцо",quantity:"2 шт."});
  const names = ["творог","яйцо"];
  const {free} = menu.remainingStock(names, new Map([["творог","40 г"],["яйцо","2 шт"]]), [], new Map());
  const result = menu.planThree(20, [], new Map(), [a,b], names, free);
  assert.deepEqual(plain(result.map(p => p.entry.id)), [16]);
  assert.equal(result[0].balances.length,2);
});

test("Переносим исходное количество на всю неделю, включая уже зарезервированное", () => {
  const shopping = load("shopping-list.ts");
  const book = new Map([[11, portion(11,"100 г")], [12, portion(12,"150 г")]]);
  const stock = new Map([["творог", "0,25 кг"]]);
  const reserved = menu.remainingStock(["творог"],stock,[first],book);
  assert.equal(reserved.free.get("творог").milli,150000);
  const items = menu.groceries([first,{...second,batches:1}],book).items;
  const seed = shopping.shoppingStock(items,menu.remainingStock(["творог"],stock,[],book).free);
  assert.deepEqual(plain(seed),{"0":"250"});
  assert.equal(shopping.stockBalance(items,[false],seed)[0].covered,true);
});

test("Разные написания не удваивают остаток; несовместимые меры не участвуют", () => {
  const shopping = load("shopping-list.ts");
  const items = ["1 ст. л.", "2 мл", "150 г", "200 г", "25 г"].map((quantity,i) =>
    ({ name: i % 2 ? "свёкла" : "Свекла ", quantity }));
  const stock = new Map([["свекла", "0,25 кг"]]);
  const starting = menu.remainingStock(["свекла"],stock,[],new Map()).free;
  const seed = shopping.shoppingStock(items,starting);
  assert.deepEqual(plain(seed),{"2":"150","3":"100"});
  assert.equal(starting.get("свекла").milli,250000);
  const cost = shopping.stockBalance(items,items.map(()=>false),seed);
  assert.equal(cost[3].item.quantity,"100 г");
  assert.ok(cost[2].covered && !cost[4].covered);
});

test("Большая книга учитывает поздние подходящие блюда и не тратит запас дважды", () => {
  const dishes = Array.from({length: 500}, (_, i) => portion(i + 1, i < 497 ? "1000 г" : "100 г"));
  const {free} = menu.remainingStock(["творог"], new Map([["творог", "300 г"]]), [], new Map());
  const draft = choices => menu.planThree(0, [], new Map(), choices, ["творог"], free);
  const selected = draft(dishes);
  assert.deepEqual(plain(selected.map(item => item.dish.id)), [498, 499, 500]);
  assert.equal(selected.at(-1).balances[0], "творог: нужно 100 г, останется 0 г");
  assert.deepEqual(plain(draft(dishes.slice().reverse())), plain(selected));
  assert.equal(free.get("творог").milli, 300000);
});

test("В большой книге сохраняем экономные варианты для нескольких блюд", () => {
  const dishes = Array.from({length: 60}, (_, i) => portion(i + 1, i < 57 ? "300 г" : "100 г"));
  const {free} = menu.remainingStock(["творог"], new Map([["творог", "300 г"]]), [], new Map());
  const selected = menu.planThree(0, [], new Map(), dishes, ["творог"], free);
  assert.deepEqual(plain(selected.map(item => item.dish.id)), [58, 59, 60]);
  const blocked = dishes.map(item => item.id > 57 ? {...item, availability: "blocked"} : item);
  assert.equal(menu.planThree(0, [], new Map(), blocked, ["творог"], free).length, 1);
});

test("500 подходящих блюд не запускают перебор всех троек", () => {
  let ingredientReads = 0;
  const dishes = Array.from({length: 500}, (_, i) => {
    const dish = portion(i + 1, "100 г");
    const ingredients = dish.ingredients;
    Object.defineProperty(dish, "ingredients", { get() {
      assert.ok(++ingredientReads < 100000, "Превышен допустимый объём работы со списком ингредиентов");
      return ingredients;
    } });
    return dish;
  });
  const {free} = menu.remainingStock(["творог"], new Map([["творог", "300 г"]]), [], new Map());
  const selected = menu.planThree(0, [], new Map(), dishes, ["творог"], free);
  assert.deepEqual(plain(selected.map(item => item.dish.id)), [1, 2, 3]);
  assert.ok(ingredientReads < 100000);
});
