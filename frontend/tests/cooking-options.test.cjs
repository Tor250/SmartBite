const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");

const input = readFileSync(path.join(__dirname, "../app/CookingOptions.tsx"), "utf8");
const output = ts.transpileModule(input, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
} }).outputText;

function walk(element) {
  if (Array.isArray(element)) return element.flatMap(walk);
  return React.isValidElement(element) ? [element, ...walk(element.props.children)] : [];
}

function harness(initial = []) {
  const exports = {}, slots = [];
  let position = 0, selected = initial, effects;
  vm.runInNewContext(output, { exports, AbortController, require(name) {
    if (name === "react/jsx-runtime") return require(name);
    if (name === "./api") return { api(url) {
      assert.equal(url, "/api/cooking/options");
      return Promise.resolve([{ name: "Силиконовый коврик", category: "Выпечка" }]);
    } };
    if (name !== "react") throw new Error("Неожиданный импорт: " + name);
    return {
      useState(value) {
        const index = position++;
        if (!(index in slots)) slots[index] = value;
        return [slots[index], (next) => { slots[index] = next; }];
      },
      useRef(value) { const i = position++; return slots[i] ??= { current: value }; },
      useEffect(effect) { effects ??= effect(); },
    };
  } });
  function render() {
    position = 0;
    return walk(exports.default({ selected, onChange: (items) => { selected = Array.from(items); } }));
  }
  render();
  function query() { return render().find((node) => node.props.id === "cooking-option-search"); }
  return {
    query, find: (value) => query().props.onChange({ target: { value } }),
    choices: () => render().filter((node) => node.type === "input" && node.props.type === "checkbox"),
    addButton: () => render().find((node) => node.type === "button" && node.props.children === "Добавить"),
    get selected() { return selected; },
    close() { effects?.(); },
  };
}

test("Посуда из каталога выбирается поиском, затем видна в чипсах и удаляется", async () => {
  const h = harness();
  await Promise.resolve();
  const normal = h.choices().length;
  h.find("коврик");
  assert.equal(h.choices().length, normal + 1);
  h.choices().at(-1).props.onChange();
  assert.deepEqual(h.selected, ["Силиконовый коврик"]);
  assert.equal(h.query().props.value, "");
  assert.equal(h.choices().at(-1).props.checked, true);
  h.choices().at(-1).props.onChange();
  assert.deepEqual(h.selected, []);
  h.close();
});

test("Enter добавляет свой вариант без отправки формы, дубликаты и лимит исключены", () => {
  const h = harness(["Духовка"]);
  h.find("  Мой   казан  ");
  let prevented = false;
  h.query().props.onKeyDown({ key: "Enter", nativeEvent: { isComposing: false }, preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.deepEqual(h.selected, ["Духовка", "Мой казан"]);
  h.find("мой казан");
  assert.equal(h.addButton().props.disabled, true);
  h.addButton().props.onClick();
  assert.equal(h.selected.length, 2);
  h.close();
  const full = harness(Array.from({ length: 12 }, (_, i) => "Посуда " + i));
  full.find("Новый вариант");
  assert.equal(full.addButton().props.disabled, true);
  assert.equal(full.choices()[0].props.disabled, true);
  assert.equal(full.choices().at(-1).props.disabled, false);
  full.close();
});
