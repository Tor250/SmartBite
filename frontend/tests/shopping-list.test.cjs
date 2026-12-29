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

function load(hooks, clipboard) {
  const exports = {};
  vm.runInNewContext(component, { exports, navigator: { clipboard },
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
function harness(clipboard, missing = ["Томат", "Масло"]) {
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
  }, clipboard);
  function render() { i = 0; return Page({ ingredients, missing }); }
  function button(label) {
    return walk(render()).find(node => node.type === "button" &&
      (label === "toggle" ? node.props["aria-controls"] === "shopping-test" : node.props.children === label));
  }
  const inputs = () => walk(render()).filter(node => node.type === "input");
  return {
    button, html: () => renderToStaticMarkup(render()),
    click(label) {
      const action = button(label);
      assert.ok(action && !action.props.disabled, "Недоступно: " + label);
      return action.props.onClick();
    },
    check(index) { inputs()[index].props.onChange(); },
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
