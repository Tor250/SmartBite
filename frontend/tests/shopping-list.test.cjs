const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function compile(name) {
  return ts.transpileModule(readFileSync(path.join(__dirname, "../app", name), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
}
const logic = {};
vm.runInNewContext(compile("shopping-list.ts"), { exports: logic });
const component = compile("RecipeIngredients.tsx");
const ingredients = Object.freeze([
  { name: "Рис", quantity: "100 г" }, { name: "Томат", quantity: "1 шт." },
  { name: "Масло", quantity: null }, { name: "Вода", quantity: "200 мл" },
].map(Object.freeze));

test("Запасы известны, неизвестны или не совпадают со старой записью", () => {
  const marks = missing => Array.from(logic.initialMarks(ingredients, missing));
  assert.deepEqual(marks(["  томат ", "МАСЛО"]), [true, false, false, true]);
  assert.deepEqual(marks([]), [true, true, true, true]);
  assert.deepEqual(marks(undefined), [false, false, false, true]);
  assert.deepEqual(marks(["томат", "старое название"]), [false, false, false, true]);
  assert.deepEqual(marks(["Вода"]), [true, true, true, false]);
});

test("Питьевые продукты не отбрасываются по подстроке «вода»", () => {
  const items = ["кипяток", "вода", "Вода с лимоном", "кокосовая вода", "минеральная вода"].map(name => ({ name }));
  assert.deepEqual(Array.from(logic.initialMarks(items)), [true, true, false, false, false]);
});

test("Повторы и разные единицы остаются отдельными строками, переносы внутри полей не создают новую позицию", () => {
  const items = [
    { name: " Масло ", quantity: "20 г", source: "PRIVATE" }, { name: "Масло", quantity: "1 ст.\n л." },
    { name: "Свежая\r\n  зелень", quantity: "  " }, { name: "Соль", quantity: null },
  ];
  assert.equal(logic.shoppingText(items, [false, false, false, true]),
    "• Масло — 20 г\n• Масло — 1 ст. л.\n• Свежая зелень");
  assert.equal(logic.shoppingText(items, [true, false, true, true]), "• Масло — 1 ст. л.");
  assert.equal(logic.shoppingText(items, [true, true, true, true]), "");
});

function load(hooks, clipboard, share) {
  const exports = {};
  vm.runInNewContext(component, { exports, navigator: { clipboard, share },
    require(name) {
      if (name === "./shopping-list") return logic;
      if (name === "./ShoppingCost") return { default: () => null };
      if (name === "react") return hooks;
      if (name === "react/jsx-runtime") return require(name);
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  return exports.default;
}

test("У страницы без JavaScript остаются состав и количества, специальные символы экранированы", () => {
  const Page = load(React);
  const html = renderToStaticMarkup(React.createElement(Page, {
    ingredients: [{ name: "<рис>", quantity: "1 стакан" }], missing: ["<рис>"],
  }));
  assert.match(html, /&lt;рис&gt;/);
  assert.match(html, /1 стакан/);
  assert.match(html, /aria-expanded="false"/);
  assert.doesNotMatch(html, /<рис>|type="checkbox"|<textarea/);
});

function walk(value) {
  if (Array.isArray(value)) return value.flatMap(walk);
  if (!React.isValidElement(value)) return [];
  return [value, ...walk(value.props.children)];
}

// Вызываем обработчики компонента без DOM, сети и настоящего буфера обмена.
function harness(clipboard, missing = ["Томат", "Масло"], share, initialStock) {
  const slots = [];
  let i = 0;
  const Page = load({
    useId: () => "shopping-test",
    useRef(value) { const j = i++; return slots[j] ??= { current: value }; },
    useState(value) {
      const j = i++;
      if (!(j in slots)) slots[j] = typeof value === "function" ? value() : value;
      return [slots[j], update => { slots[j] = typeof update === "function" ? update(slots[j]) : update; }];
    },
  }, clipboard, share);
  function render() { i = 0; // В недельном плане нет подсказок missing от генератора отдельного рецепта.
    return Page({ ingredients, ...(missing === null ? {} : { missing }), initialStock }); }
  function button(label) {
    return walk(render()).find(node => node.type === "button" &&
      (label === "toggle" ? node.props["aria-controls"] === "shopping-test" : node.props.children === label));
  }
  const inputs = () => walk(render()).filter(node => node.type === "input" && node.props.type === "checkbox");
  return {
    button, html: () => renderToStaticMarkup(render()),
    click(label) {
      const action = button(label);
      assert.ok(action && !action.props.disabled, "Недоступно: " + label);
      return action.props.onClick();
    },
    check(index) { inputs()[index].props.onChange(); },
    stock(index, value) { walk(render()).filter(n => n.type === "input" && n.props.inputMode === "decimal")[index].props.onChange({ target: { value } }); },
    cost() { return walk(render()).find(n => Array.isArray(n.props.marks)).props; },
    checked: () => inputs().map(node => node.props.checked),
    manual: () => walk(render()).find(node => node.type === "textarea"),
  };
}

test("После отметок копируется только остаток; сворачивание не сбрасывает выбор", async () => {
  const copies = [];
  const h = harness({ writeText: async text => copies.push(text) });
  assert.equal(h.button("toggle").props["aria-expanded"], false);
  assert.deepEqual(copies, []);
  h.click("toggle");
  assert.deepEqual(h.checked(), [true, false, false, true]);
  assert.match(h.html(), /Осталось купить: 2/);
  h.check(2);
  h.click("toggle");
  assert.equal(h.checked().length, 0);
  assert.match(h.html(), /Осталось купить: 1/);
  h.click("toggle");
  assert.deepEqual(h.checked(), [true, false, true, true]);
  await h.click("Скопировать список");
  assert.deepEqual(copies, ["• Томат — 1 шт."]);
  assert.match(h.html(), /Список скопирован/);
  h.check(1);
  assert.equal(h.button("Скопировать список"), undefined);
  assert.match(h.html(), /Всё есть/);
  h.click("Снять все отметки");
  assert.deepEqual(h.checked(), [false, false, false, false]);
  h.click("Вернуть как было");
  assert.deepEqual(h.checked(), [true, false, false, true]);
  assert.doesNotMatch(h.html(), /Список скопирован/);
});

test("Даже если всё дома, можно включить закончившийся продукт, включая воду", async () => {
  const output = [];
  const h = harness({ writeText: value => output.push(value) }, []);
  h.click("toggle");
  assert.match(h.html(), /Всё есть/);
  h.check(3);
  await h.click("Скопировать список");
  assert.deepEqual(output, ["• Вода — 200 мл"]);
});

for (const [label, clipboard] of [
  ["запрете записи", { writeText: async () => { throw Error("PRIVATE"); } }],
  ["отсутствии API", undefined],
]) {
  test("Ручное копирование при " + label + ": только актуальные строки", async () => {
    const h = harness(clipboard);
    h.click("toggle");
    await h.click("Скопировать список");
    assert.equal(h.manual().props.value, "• Томат — 1 шт.\n• Масло");
    assert.ok(h.manual().props.readOnly);
    assert.doesNotMatch(h.html(), /PRIVATE|Список скопирован/);
    h.check(1);
    assert.equal(h.manual(), undefined);
    await h.click("Скопировать список");
    assert.equal(h.manual().props.value, "• Масло");
  });
}

test("Поздний ответ буфера не подтверждает уже изменённый список", async () => {
  let complete;
  const h = harness({ writeText: () => new Promise(resolve => { complete = resolve; }) });
  h.click("toggle");
  const pending = h.click("Скопировать список");
  assert.equal(h.button("Скопировать список").props.disabled, true);
  h.check(1);
  complete();
  await pending;
  assert.doesNotMatch(h.html(), /Список скопирован/);
  assert.equal(h.button("Скопировать список").props.disabled, false);
});

test("Общий список вычитает точный резерв для каждой строки, по-разному для массы, объёма и штук", () => {
  const values = ["0,7 кг", "1.25 л", "2 шт.", "1 ч. л.", null, "0,29 г"];
  const items = values.map(quantity => ({ name: "Товар", quantity }));
  const rows = logic.stockBalance(items, [], { 0:"250", 1:"1200", 2:"3", 5:"0.001" });
  assert.deepEqual(Array.from(rows, r => r.inputUnit), ["г","мл","шт",undefined,undefined,"г"]);
  assert.equal(rows[2].note, "Останется: 1 шт");
  assert.equal(rows[5].note, "Докупить: 0,289 г");
  assert.equal(logic.shoppingText(rows.map(r => r.item), rows.map(r => r.covered)),
    "• Товар — 450 г\n• Товар — 50 мл\n• Товар — 1 ч. л.\n• Товар\n• Товар — 0,289 г");
  assert.deepEqual(items.map(i => i.quantity), values);
});

test("Не угадываем отрицательные количества, диапазоны, единицы и сломанную десятичную запись", () => {
  for (const raw of ["5г", "-1", "3e2", "1-2", "1.1234", "1,5,0", "∞", "7.", "+2"]) {
    assert.equal(logic.stockBalance(ingredients, [], { 0:raw })[0].invalid, true);
  }
  for (const quantity of [null, "1 пачка", "100–200 г", "сто", "2 стакана", "0 г"]) {
    assert.equal(logic.stockBalance([{ name:"Рис",quantity }], [], {})[0].inputUnit, undefined);
  }
});

test("Частичные запасы одинаковы в стоимости, буфере и отправке. Сброс возвращает прежние количества", async () => {
  const copies = [], shares = [];
  const h = harness({ writeText: value => copies.push(value) }, undefined, data => shares.push(data));
  h.click("toggle"); h.check(0); h.click("Часть уже дома"); h.stock(0, "25,5"); h.stock(1, "1");
  assert.match(h.html(), /Хватит ровно/);
  assert.match(h.html(), /Докупить: 74,5 г/);
  assert.equal(h.cost().ingredients[0].quantity,"74,5 г");
  assert.deepEqual(Array.from(h.cost().marks),[false,true,false,true]);
  await h.click("Скопировать список");
  await h.click("Поделиться списком");
  assert.equal(copies[0], "• Рис — 74,5 г\n• Масло");
  assert.deepEqual({...shares[0]}, { text: copies[0] });
  h.stock(0, "20-40");
  assert.match(h.html(), /Проверьте количество/);
  assert.equal(h.button("Скопировать список"), undefined);
  assert.equal(h.button("Поделиться списком"), undefined);
  h.click("Сбросить количества");
  assert.equal(h.cost().ingredients[0].quantity, "100 г");
  assert.equal(h.cost().marks[1], false);
});

test("Редактирование и сворачивание не дают отправить старые количества", async () => {
  let reject;
  const h = harness(undefined, undefined, () => new Promise((_,no) => { reject=no; }));
  h.click("toggle"); h.check(0); h.click("Часть уже дома"); h.stock(0,"35");
  const pending = h.click("Поделиться списком");
  h.stock(0,"90"); reject(Error("PRIVATE")); await pending;
  assert.equal(h.manual(),undefined);
  h.click("Скрыть количества"); h.click("toggle"); h.click("toggle");
  assert.match(h.html(),/Докупить: 10 г/);
  await h.click("Скопировать список");
  assert.equal(h.manual().props.value,"• Рис — 10 г\n• Томат — 1 шт.\n• Масло");
  h.check(0); h.check(0);
  assert.doesNotMatch(h.html(),/Докупить: 10 г/);
});

test("Выбор приложения отменён или не поддерживается", async () => {
  const h = harness(undefined, undefined, async () => { throw { name: "AbortError" }; });
  h.click("toggle"); await h.click("Поделиться списком");
  assert.equal(h.manual(),undefined);
  const old = harness();
  old.click("toggle"); await old.click("Поделиться списком");
  assert.equal(old.manual().props.value,"• Томат — 1 шт.\n• Масло");
});

test("Запас из меню влияет на расчёт и копирование, его можно исправить и сбросить", async () => {
  const copies = [];
  const h = harness({writeText: async text => { copies.push(text); }}, null, undefined, {0:"65",1:"1"});
  h.click("toggle");
  assert.deepEqual(Array.from(h.cost().marks), [false,true,false,true]);
  assert.equal(h.cost().ingredients[0].quantity,"35 г");
  await h.click("Скопировать список");
  assert.deepEqual(copies, ["• Рис — 35 г\n• Масло"]);
  h.stock(0,"60");
  assert.equal(h.cost().ingredients[0].quantity,"40 г");
  h.click("Сбросить количества");
  assert.equal(h.cost().ingredients[0].quantity,"100 г");
  assert.deepEqual(Array.from(h.cost().marks), [false,false,false,true]);
});
