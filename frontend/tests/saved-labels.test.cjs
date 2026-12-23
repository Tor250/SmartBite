const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

class ApiError extends Error { constructor(message, status) { super(message); this.status = status; } }
function load(filename, dependencies = {}, globals = {}) {
  const compiled = ts.transpileModule(readFileSync(path.join(__dirname, "../app", filename), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(compiled, { exports, Error, AbortController, URL, URLSearchParams, ...globals,
    require(name) {
      if (Object.hasOwn(dependencies, name)) return dependencies[name];
      if (name === "react" || name === "react/jsx-runtime") return require(name);
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  return exports;
}
const helpers = load("saved-labels.ts"), plain = (value) => JSON.parse(JSON.stringify(value));
function item(changes = {}) {
  return { key: "11:0", name: "Мой йогурт", kcal: 60, protein: 8, fat: 2, carbs: 3,
    recipe_created_at: "2026-12-22T12:00:00.123456Z", ...changes };
}
function body(changes = {}) {
  return { items: [item()], recipe_limit: 200, item_limit: 20, limited: false, has_sources: true,
    nutrient_basis: "100g", ...changes };
}
function walk(value) {
  if (Array.isArray(value)) return value.flatMap(walk);
  return React.isValidElement(value) ? [value, ...walk(value.props.children)] : [];
}
function text(value) {
  if (value == null || typeof value === "boolean") return "";
  if (Array.isArray(value)) return value.map(text).join("");
  return React.isValidElement(value) ? text(value.props.children) : String(value);
}

test("Декодер копирует только закрытые значения на 100 г и сохраняет известный ноль", () => {
  const value = body({ items: [item({ name: "🍲".repeat(200), kcal: 0, protein: 0, fat: 0, carbs: 0 })] });
  const decoded = helpers.decodeSavedLabels(value);
  assert.equal(decoded.items[0].name, "🍲".repeat(200)); assert.equal(decoded.items[0].kcal, 0);
  value.items[0].kcal = 10; assert.equal(decoded.items[0].kcal, 0);
  assert.deepEqual(Object.keys(decoded.items[0]).sort(), ["key", "name", "kcal", "protein", "fat", "carbs", "recipe_created_at"].sort());
  assert.equal(helpers.decodeSavedLabels(body({ items: [], has_sources: false })).has_sources, false);
  assert.equal(helpers.labelFactText(0), "0"); assert.equal(helpers.labelFactText(0.0000001), "1e-7");
  assert.equal(helpers.labelFactText(66.8), "66,8");
});

test("Неполный, расширенный или неверный ответ не становится этикеткой с нулями", () => {
  const changes = [
    (v) => { v.nutrient_basis = "100ml"; }, (v) => { v.recipe_limit = 0; }, (v) => { v.item_limit = 21; },
    (v) => { v.items = null; }, (v) => { v.limited = "false"; }, (v) => { v.has_sources = false; },
    (v) => { v.email = "PRIVATE_EXTRA"; }, (v) => { v.items[0].grams = 100; },
    (v) => { v.items[0].user_id = "PRIVATE_OWNER"; }, (v) => { v.items[0].kcal = null; },
    (v) => { v.items[0].kcal = true; }, (v) => { v.items[0].kcal = "60"; },
    (v) => { v.items[0].kcal = 1001; }, (v) => { v.items[0].protein = -1; },
    (v) => { v.items[0].fat = Infinity; }, (v) => { v.items[0].carbs = NaN; },
    (v) => { v.items[0].name = " "; }, (v) => { v.items[0].name = "я".repeat(201); },
    (v) => { v.items[0].key = "0:0"; }, (v) => { v.items[0].key = "11:40"; },
    (v) => { v.items[0].recipe_created_at = "2026-02-31T12:00:00Z"; },
    (v) => { v.items[0].recipe_created_at = "2026-12-22T12:00:00"; },
    (v) => { v.items.push({ ...v.items[0] }); },
    (v) => { v.items = Array.from({ length: 21 }, (_, i) => item({ key: `${i + 1}:0` })); },
  ];
  for (const change of changes) {
    const value = body(); change(value);
    assert.throws(() => helpers.decodeSavedLabels(value), (error) => {
      assert.equal(error.message, "Некорректный список сохранённых этикеток."); return true;
    });
  }
  assert.equal(helpers.decodeSavedLabels(body({ items: [item({ key: "9223372036854775807:39" })] })).items.length, 1);
});

test("Состояние другого аккаунта, рецепта, запроса или ревизии скрыто до эффекта", () => {
  const state = { owner: "a", context: "recipe-11", query: "йогурт", revision: 1, status: "ready", data: body() };
  for (const args of [["b", "recipe-11", "йогурт", 1], ["a", "recipe-12", "йогурт", 1],
    ["a", "recipe-11", "творог", 1], ["a", "recipe-11", "йогурт", 2], ["", "recipe-11", "йогурт", 1]]) {
    assert.deepEqual(plain(helpers.visibleLabels(state, ...args)), { status: "loading" });
  }
  assert.equal(helpers.filterSavedLabels([item()], "  ЙОГУРТ ").length, 1);
});

// Контроллер с настоящими hooks/обработчиками и синтетическими DOM, API и хранилищем.
function harness(options = {}) {
  const calls = [], chosen = [], focuses = [], slots = [], pending = new Map(), elements = new Map();
  let props = { token: "owner-a", contextKey: "recipe-11:0", ingredientName: "йогурт", disabled: false,
    onChoose: (label) => { chosen.push(plain(label)); return true; }, ...options };
  const storage = new Map([["smartbite-token", props.token]]);
  let cursor = 0, tree, dirty = false, writes = 0;
  const changed = (a, b) => !a || a.length !== b.length || a.some((value, i) => !Object.is(value, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const index = cursor++, slot = slots[index] || (slots[index] = { value: typeof initial === "function" ? initial() : initial });
      return [slot.value, (update) => { const value = typeof update === "function" ? update(slot.value) : update;
        if (!Object.is(value, slot.value)) { slot.value = value; dirty = true; writes++; } }];
    },
    useRef(initial) { const index = cursor++; return (slots[index] || (slots[index] = { ref: { current: initial } })).ref; },
    useId() { return "test-" + cursor++; },
    useEffect(effect, deps) {
      const index = cursor++, slot = slots[index] || (slots[index] = {}); slot.effect = effect;
      if (changed(slot.deps, deps)) { slot.deps = deps; pending.set(index, effect); }
    },
  };
  const Component = load("SavedLabelPicker.tsx", { react: hooks, "./saved-labels": helpers,
    "./api": { ApiError, api(url, init, token) {
      return new Promise((resolve, reject) => calls.push({ url, init, token, resolve, reject }));
    } },
  }, { window: { sessionStorage: { getItem: (key) => storage.get(key) ?? null } } }).default;
  function render() {
    cursor = 0; dirty = false; tree = Component(props);
    for (const node of walk(tree)) {
      const ref = Object.getOwnPropertyDescriptor(node.props, "ref")?.value || Object.getOwnPropertyDescriptor(node, "ref")?.value;
      if (ref && typeof ref === "object") {
        const key = node.type + ":" + (node.props.id || "opener");
        if (!elements.has(key)) elements.set(key, { isConnected: true, focus: () => focuses.push(node.type) });
        ref.current = elements.get(key);
      }
    }
    return tree;
  }
  async function settle() {
    let idle = 0;
    for (let turn = 0; turn < 50; turn++) {
      let work = false;
      if (dirty || tree === undefined) { render(); work = true; }
      if (pending.size) { const effects = [...pending.entries()]; pending.clear(); work = true;
        for (const [index, effect] of effects) { slots[index].cleanup?.(); slots[index].cleanup = effect(); } }
      await Promise.resolve();
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 4) return;
    }
    assert.fail("Цикл render/effect не завершился");
  }
  const h = {
    calls, chosen, focuses, storage, render, settle,
    get writes() { return writes; }, html: () => renderToStaticMarkup(tree),
    nodes: () => walk(tree),
    button(label) { const node = walk(tree).find((node) => node.type === "button" && text(node).includes(label)); assert.ok(node, label); return node; },
    async click(label) { const node = h.button(label); assert.ok(!node.props.disabled); node.props.onClick(); await settle(); },
    async resolve(index, value) { calls[index].resolve(value); await settle(); },
    async reject(index, error) { calls[index].reject(error); await settle(); },
    async search(value) { const node = walk(tree).find((node) => node.type === "input"); node.props.onChange({ target: { value } }); await settle(); },
    renderOnly(changes) { props = { ...props, ...changes }; if (Object.hasOwn(changes, "token")) storage.set("smartbite-token", changes.token); return render(); },
    async update(changes) { h.renderOnly(changes); await settle(); },
    async strictReplay() { for (const slot of slots) slot?.cleanup?.(); for (const slot of slots) if (slot?.effect) slot.cleanup = slot.effect(); await settle(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
  render(); return h;
}
async function ready(options) { const h = harness(options); await h.settle(); return h; }

test("Открытие делает один собственный GET; Enter применяет поиск без отправки родительской формы", async () => {
  const h = await ready(); assert.equal(h.calls.length, 0);
  await h.click("Взять этикетку"); assert.equal(h.calls.length, 1); assert.equal(h.calls[0].token, "owner-a");
  assert.equal(new URL(h.calls[0].url, "https://synthetic.example.test").searchParams.get("q"), "йогурт");
  assert.deepEqual(h.focuses, ["input"]);
  await h.search("  творог  "); assert.equal(h.calls.length, 1);
  assert.equal(h.nodes().find((node) => node.type === "input").props.value, "  творог  ");
  let prevented = false;
  h.nodes().find((node) => node.type === "input").props.onKeyDown({ key: "Enter", preventDefault() { prevented = true; } });
  await h.settle(); assert.equal(prevented, true); assert.equal(h.calls.length, 2);
  assert.equal(h.calls[0].init.signal.aborted, true);
  assert.equal(new URL(h.calls[1].url, "https://synthetic.example.test").searchParams.get("q"), "  творог  ");
  await h.resolve(1, body({ items: [item({ name: "Мой творог" })] }));
  assert.match(h.html(), /Мой творог/); assert.equal(h.focuses.length, 1);
  await h.resolve(0, body()); assert.doesNotMatch(h.html(), /Мой йогурт/); assert.match(h.html(), /Мой творог/); h.unmount();
});

test("Явный выбор передаёт только пять полей; Escape закрывает список и возвращает фокус", async () => {
  const h = await ready(); await h.click("Взять этикетку"); await h.resolve(0, body());
  assert.ok(h.nodes().filter((node) => node.type === "button").every((node) => node.props.type === "button"));
  const input = h.nodes().find((node) => node.type === "input"), label = h.nodes().find((node) => node.type === "label");
  assert.equal(label.props.htmlFor, input.props.id);
  await h.click("Использовать эту этикетку");
  assert.deepEqual(h.chosen, [{ name: "Мой йогурт", kcal: 60, protein: 8, fat: 2, carbs: 3 }]);
  assert.match(h.html(), /Этикетка подставлена/); assert.doesNotMatch(h.html(), /recipe_created_at|owner-a/);
  await h.click("Взять этикетку"); await h.resolve(1, body());
  let prevented = false, stopped = false;
  h.nodes().find((node) => node.type === "section").props.onKeyDown({ key: "Escape", preventDefault() { prevented = true; }, stopPropagation() { stopped = true; } });
  await h.settle(); assert.ok(prevented && stopped);
  assert.equal(h.button("Взять этикетку").props["aria-expanded"], false); assert.equal(h.focuses.at(-1), "button"); h.unmount();
});

test("Ошибка, отсутствие источников и отсутствие совпадений — разные состояния", async () => {
  const h = await ready(); await h.click("Взять этикетку"); await h.reject(0, new ApiError("PRIVATE_FAILURE", 503));
  assert.match(h.html(), /Не удалось загрузить/); assert.doesNotMatch(h.html(), /PRIVATE_FAILURE|Показано по этому поиску: 0/);
  await h.click("Повторить загрузку этикеток"); await h.resolve(1, body({ items: [] }));
  assert.match(h.html(), /По этому названию этикетки не нашлись/); assert.doesNotMatch(h.html(), /пока нет ручных этикеток/);
  await h.click("Обновить свои этикетки"); await h.resolve(2, body({ items: [], has_sources: false }));
  assert.match(h.html(), /пока нет ручных этикеток/); h.unmount();
});

test("Смена владельца или рецепта скрывает старый список сразу и не разбирает поздний ответ", async () => {
  for (const changes of [{ token: "owner-b" }, { contextKey: "recipe-12:0" }]) {
    const h = await ready(); await h.click("Взять этикетку");
    h.renderOnly(changes); assert.doesNotMatch(h.html(), /На 100 г:|Найти свою этикетку/);
    let accessed = 0;
    h.calls[0].resolve({ ...body(), get items() { accessed++; throw new Error("PRIVATE_OLD_REPLY"); } }); await h.settle();
    assert.equal(accessed, 0); assert.equal(h.calls[0].init.signal.aborted, true); assert.equal(h.calls.length, 1);
    await h.click("Взять этикетку"); assert.equal(h.calls.length, 2); h.unmount();
  }
});

test("Старый выбор после refresh, отключения формы или смены хранилища не применяется", async () => {
  const h = await ready(); await h.click("Взять этикетку"); await h.resolve(0, body());
  const old = h.button("Использовать эту этикетку").props.onClick;
  await h.click("Обновить свои этикетки"); old(); assert.equal(h.chosen.length, 0);
  await h.resolve(1, body()); const action = h.button("Использовать эту этикетку").props.onClick;
  await h.update({ disabled: true }); action(); assert.equal(h.chosen.length, 0);
  await h.update({ disabled: false }); h.storage.set("smartbite-token", "other-session"); action();
  assert.equal(h.chosen.length, 0); h.unmount();
});

test("StrictMode и размонтирование не допускают поздней записи", async () => {
  const h = await ready(); await h.click("Взять этикетку"); await h.strictReplay();
  assert.equal(h.calls.length, 2); assert.equal(h.calls[0].init.signal.aborted, true);
  await h.resolve(0, body({ items: [item({ name: "PRIVATE_OLD_LABEL" })] })); assert.doesNotMatch(h.html(), /PRIVATE_OLD_LABEL/);
  const writes = h.writes; h.unmount(); await h.resolve(1, body()); assert.equal(h.writes, writes);
});

test("Отказ родителя не подтверждается как успешное применение", async () => {
  const h = await ready({ onChoose: () => false }); await h.click("Взять этикетку"); await h.resolve(0, body());
  await h.click("Использовать эту этикетку"); assert.doesNotMatch(h.html(), /Этикетка подставлена/);
  assert.equal(h.button("Скрыть список этикеток").props["aria-expanded"], true); h.unmount();
});

test("Неверная единица источника не предлагается для копирования, а имя остаётся обычным текстом", async () => {
  const h = await ready(); await h.click("Взять этикетку"); await h.resolve(0, body({ nutrient_basis: "100ml" }));
  assert.match(h.html(), /Не удалось загрузить/); assert.doesNotMatch(h.html(), /Использовать эту этикетку/);
  assert.equal(h.chosen.length, 0); await h.click("Повторить загрузку этикеток");
  await h.resolve(1, body({ items: [item({ name: '<img src=x onerror="synthetic()"> йогурт' })] }));
  assert.match(h.html(), /&lt;img/); assert.doesNotMatch(h.html(), /<img/); h.unmount();
});

test("SSR и гостевой показ не читают DOM/сессию и не делают запросов", () => {
  const Component = load("SavedLabelPicker.tsx", { "./saved-labels": helpers,
    "./api": { ApiError, api: () => assert.fail("SSR API") } }).default;
  const props = { token: "PRIVATE_TOKEN", contextKey: "PRIVATE_RECIPE", ingredientName: "PRIVATE_NAME", disabled: false, onChoose: () => false };
  const html = renderToStaticMarkup(React.createElement(Component, props));
  assert.match(html, /Взять этикетку/); assert.doesNotMatch(html, /PRIVATE_/);
  assert.equal(renderToStaticMarkup(React.createElement(Component, { ...props, token: "" })), "");
});
