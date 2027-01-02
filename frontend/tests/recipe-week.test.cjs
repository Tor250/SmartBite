const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function load(file, dependencies = {}, globals = {}) {
  const source = ts.transpileModule(readFileSync(path.join(__dirname, "../app", file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(source, { exports, AbortController, ...globals,
    require: name => dependencies[name] ?? require(name) });
  return exports;
}
const library = load("recipe-library.ts");
const menu = load("week-menu.ts", { "./recipe-library": library });
const archive = load("week-archive.ts", { "./week-menu": menu });
const account = load("week-account.ts", { "./week-archive": archive });
const filters = load("library-filters.ts", {}, { URL, URLSearchParams });
const planning = load("recipe-week.ts", { "./week-archive": archive });
const WEEK = "2027-01-04", DAY = "2027-01-06";
const entry = (slot = 0, id = 5, extra = {}) => ({ slot, id, batches: 1, done: false, ...extra });
const plan = (version = 0, entries = [], week = WEEK) => ({ week, version, entries });
const plain = value => JSON.parse(JSON.stringify(value));
class ApiError extends Error { constructor(message, status) { super(message); this.status = status; } }

test("Календарный день использует локальные поля, а номер недели не зависит от часового пояса", () => {
  assert.equal(planning.localDay({ getFullYear: () => 2027, getMonth: () => 0, getDate: () => 2 }), "2027-01-02");
  assert.deepEqual(plain(planning.recipeTarget("2027-01-03", 2, 9, 2)),
    { date: "2027-01-03", week: "2026-12-28", slot: 20, id: 9, batches: 2 });
  assert.equal(planning.recipeTarget("2028-02-29", 0, 9, 1).slot, 3);
  assert.equal(planning.recipeTarget(WEEK, 0, 9, 1).slot, 0);
});

test("Неверные дата, приём пищи, ссылка и количество не превращаются в позицию", () => {
  for (const date of ["", "2027-02-29", "2027-1-04", "2027-01-04T00:00:00Z", "0000-01-03"]) {
    assert.equal(planning.recipeTarget(date, 1, 9, 1), null);
  }
  for (const [meal, id, count] of [[-1, 9, 1], [3, 9, 1], [1.5, 9, 1], ["1", 9, 1],
    [1, null, 1], [1, 0, 1], [1, "9", 1], [1, 2147483648, 1], [1, 9, 0], [1, 9, 11], [1, 9, 1.5]]) {
    assert.equal(planning.recipeTarget(DAY, meal, id, count), null);
  }
});

test("Одна позиция меняется без мутации, потерянных ссылок и сброса других отметок", () => {
  const old = plan(4, [entry(0, null), entry(7, 2, { done: true }), entry(20, 3, { batches: 3, done: true })]);
  const snapshot = JSON.stringify(old), target = planning.recipeTarget(DAY, 1, 9, 2);
  assert.deepEqual(plain(planning.withRecipe(old, target)),
    [entry(0, null), entry(7, 9, { batches: 2 }), entry(20, 3, { batches: 3, done: true })]);
  assert.equal(JSON.stringify(old), snapshot);
  assert.equal(planning.containsTarget(plan(5, [entry(7, 9, { batches: 2, done: true })]), target), true);
  assert.equal(planning.containsTarget(plan(5, [entry(7, 9)]), target), false);
  assert.throws(() => planning.withRecipe({ ...old, week: "2027-01-11" }, target));
  const full = plan(3, Array.from({ length: 21 }, (_, slot) => entry(slot)));
  assert.equal(planning.withRecipe(full, target).length, 21);
});

test("Общий клиент записывает оставшиеся NULL-ссылки и отвергает ложное подтверждение", async () => {
  const rows = [entry(0, null), entry(7, 9)], calls = [];
  const client = async (url, init) => { calls.push({ url, init }); return plan(4, rows); };
  assert.equal((await account.writeAccountPlan(client, WEEK, 3, rows)).version, 4);
  assert.deepEqual(JSON.parse(calls[0].init.body), { expected_version: 3, entries: rows });
  for (const bad of [plan(3, rows), plan(4, [entry(7, 9)]), plan(4, [entry(0, 12), entry(7, 9)])]) {
    await assert.rejects(() => account.writeAccountPlan(async () => bad, WEEK, 3, rows));
  }
  for (const invalid of [[entry(0, 0)], [entry(), entry()], [entry(0, 2, { done: 1 })]]) {
    await assert.rejects(() => account.writeAccountPlan(client, WEEK, 3, invalid));
  }
  assert.equal(calls.length, 1);
});

function walk(node) {
  if (Array.isArray(node)) return node.flatMap(walk);
  return React.isValidElement(node) ? [node, ...walk(node.props.children)] : [];
}
function text(node) {
  if (node == null || typeof node === "boolean") return "";
  if (Array.isArray(node)) return node.map(text).join("");
  return React.isValidElement(node) ? text(node.props.children) : String(node);
}

// Запускаются настоящие эффекты и обработчики; HTTP и сессия синтетические.
function harness(initial = {}) {
  const slots = [], pending = new Map(), requests = [], prompts = [];
  let token = "owner-a", props = { token, recipeId: 9, saved: true, disabled: false, ...initial };
  let cursor = 0, dirty = true, rendered = false, tree, allowConfirm = true;
  const changed = (a, b) => !a || a.length !== b.length || a.some((v, i) => !Object.is(v, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const i = cursor++;
      if (!slots[i]) slots[i] = { value: typeof initial === "function" ? initial() : initial };
      return [slots[i].value, value => {
        const next = typeof value === "function" ? value(slots[i].value) : value;
        if (!Object.is(next, slots[i].value)) { slots[i].value = next; dirty = true; }
      }];
    },
    useRef(initial) { const i = cursor++; if (!slots[i]) slots[i] = { current: initial }; return slots[i]; },
    useEffect(effect, deps) {
      const i = cursor++, slot = slots[i] || (slots[i] = {});
      if (changed(slot.deps, deps)) { slot.deps = deps; pending.set(i, effect); }
    },
  };
  const component = load("RecipeWeekPlanner.tsx", { react: hooks, "./week-menu": menu,
    "./week-account": account, "./recipe-week": planning, "./library-filters": filters,
    "./api": { ApiError, api: (url, init, account) => new Promise((resolve, reject) => requests.push({ url, init, token: account, resolve, reject })) },
  }, { sessionStorage: { getItem: () => token },
    window: { confirm: prompt => { prompts.push(prompt); return allowConfirm; } } }).default;
  function render() { cursor = 0; dirty = false; tree = component(props); rendered = true; }
  async function settle() {
    for (let turn = 0, idle = 0; turn < 45; turn++) {
      let work = false;
      if (dirty || !rendered) { render(); work = true; }
      if (pending.size) {
        const effects = [...pending]; pending.clear(); work = true;
        for (const [index, effect] of effects) { slots[index].cleanup?.(); slots[index].cleanup = effect(); }
      }
      await new Promise(resolve => setImmediate(resolve));
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 5) return;
    }
    assert.fail("Эффекты планирования рецепта не стабилизировались");
  }
  function button(label) {
    const node = walk(tree).find(n => n.type === "button" && text(n) === label);
    assert.ok(node, "Нет кнопки: " + label); return node;
  }
  const field = label => {
    const node = walk(tree).find(n => n.type === "label" && text(n).startsWith(label));
    assert.ok(node, "Нет поля: " + label);
    return walk(node).find(n => n.type === "input" || n.type === "select");
  };
  return { requests, prompts, settle, button, field, html: () => renderToStaticMarkup(tree),
    async click(label) { button(label).props.onClick(); await settle(); },
    async change(label, value) { field(label).props.onChange({ currentTarget: { value } }); await settle(); },
    confirm(value) { allowConfirm = value; },
    update(changes) { props = { ...props, ...changes }; if (Object.hasOwn(changes, "token")) token = changes.token; render(); },
    session(value) { token = value; },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
}
const ADD = "Добавить в меню", CHECK = "Проверить сохранение";
async function opened(h) {
  await h.settle(); await h.click("В меню недели"); await h.change("День", DAY);
}
async function respond(h, index, value, failure = false) {
  h.requests[index][failure ? "reject" : "resolve"](value); await h.settle();
}

test("До явного действия нет запросов; гость и несохранённый рецепт не планируются", async () => {
  const h = harness(); await opened(h); assert.equal(h.requests.length, 0); h.unmount();
  const guest = harness({ token: "" }); await guest.settle(); assert.equal(guest.html(), ""); guest.unmount();
  for (const props of [{ recipeId: null, saved: false }, { saved: false }]) {
    const unsaved = harness(props); await unsaved.settle();
    assert.match(unsaved.html(), /сначала сохраните его в книгу/);
    assert.equal(unsaved.requests.length, 0); unsaved.unmount();
  }
});

test("Добавление сначала читает версию, сохраняет остальные позиции и не отправляет профиль", async () => {
  const h = harness(); await opened(h); await h.change("Количество", "2"); await h.click(ADD);
  assert.equal(h.requests[0].url, "/api/week-plans/" + WEEK);
  assert.equal(h.requests[0].token, "owner-a");
  assert.equal(h.field("День").props.disabled, true);
  await respond(h, 0, plan(3, [entry(0, null), entry(20, 6, { done: true })]));
  const rows = [entry(0, null), entry(7, 9, { batches: 2 }), entry(20, 6, { done: true })];
  assert.deepEqual(JSON.parse(h.requests[1].init.body), { expected_version: 3, entries: rows });
  assert.equal(h.requests[1].init.method, "PUT");
  await respond(h, 1, plan(4, rows));
  assert.match(h.html(), /Добавлено в меню: 2027-01-06, обед/);
  assert.match(h.html(), /href="\/menu\?date=2027-01-06"/);
  assert.equal(h.button(ADD).props.disabled, true);
  await h.change("Приём пищи", "2"); assert.equal(h.button(ADD).props.disabled, false);
  assert.equal(h.requests.length, 2); h.unmount();
});

test("Двойное нажатие не порождает второй GET или PUT", async () => {
  const h = harness(); await opened(h);
  const action = h.button(ADD).props.onClick; action(); action(); await h.settle();
  assert.equal(h.requests.length, 1); await respond(h, 0, plan());
  action(); await h.settle(); assert.equal(h.requests.length, 2);
  await respond(h, 1, plan(1, [entry(7, 9)])); h.unmount();
});

test("Уже запланированный и приготовленный рецепт не записывается заново", async () => {
  const h = harness(); await opened(h); await h.click(ADD);
  await respond(h, 0, plan(3, [entry(7, 9, { done: true })]));
  assert.equal(h.requests.length, 1); assert.match(h.html(), /Рецепт уже в меню/);
  assert.equal(h.button(ADD).props.disabled, true); h.unmount();
});

for (const removed of [false, true]) test("Занятое место требует подтверждения, удалённая ссылка: " + removed, async () => {
  const h = harness(); await opened(h); h.confirm(false); await h.click(ADD);
  const old = plan(5, [entry(0, null), entry(7, removed ? null : 8), entry(20, 3)]);
  await respond(h, 0, old); assert.equal(h.requests.length, 1);
  assert.match(h.prompts[0], /Заменить её этим рецептом/);
  if (removed) assert.match(h.prompts[0], /удалённым рецептом/);
  assert.equal(h.field("День").props.disabled, false);
  h.confirm(true); await h.click(ADD); await respond(h, 1, old);
  const rows = [entry(0, null), entry(7, 9), entry(20, 3)];
  assert.deepEqual(JSON.parse(h.requests[2].init.body), { expected_version: 5, entries: rows });
  await respond(h, 2, plan(6, rows)); h.unmount();
});

test("Ошибка чтения не пишет и сохраняет выбранный день для явного повтора", async () => {
  const h = harness(); await opened(h); await h.click(ADD);
  await respond(h, 0, Error("synthetic read"), true);
  assert.match(h.html(), /Не удалось прочитать меню/);
  assert.equal(h.field("День").props.value, DAY); assert.equal(h.requests.length, 1);
  await h.click(ADD); assert.equal(h.requests.length, 2); h.unmount();
});

for (const error of [Error("synthetic lost reply"), new ApiError("synthetic conflict", 409)]) {
  test("Потерянный ответ или конфликт требуют чтения, без автоматического PUT: " + error.message, async () => {
    const h = harness(); await opened(h); await h.click(ADD); await respond(h, 0, plan());
    await respond(h, 1, error, true);
    assert.equal(h.requests.length, 2); assert.equal(h.field("День").props.disabled, true);
    await h.change("День", "2027-01-07"); assert.equal(h.field("День").props.value, DAY);
    await h.click(CHECK); assert.equal(h.requests[2].init.method, undefined);
    await respond(h, 2, plan(1, [entry(7, 9, { done: true })]));
    assert.match(h.html(), /Рецепт уже в меню/);
    assert.equal(h.requests.filter(r => r.init.method === "PUT").length, 1); h.unmount();
  });
}

test("Проверка неизвестного результата не заменяет другую правку; новый PUT использует свежую версию", async () => {
  const h = harness(); await opened(h); await h.click(ADD); await respond(h, 0, plan());
  await respond(h, 1, Error("lost"), true); await h.click(CHECK);
  await respond(h, 2, plan(4, [entry(7, 8), entry(20, 3)]));
  assert.equal(h.requests.length, 3); assert.match(h.html(), /Меню перечитано/);
  await h.click(ADD); await respond(h, 3, plan(5, [entry(7, 8), entry(20, 4)]));
  assert.equal(h.prompts.length, 1);
  assert.deepEqual(JSON.parse(h.requests[4].init.body), { expected_version: 5, entries: [entry(7, 9), entry(20, 4)] });
  await respond(h, 4, plan(6, [entry(7, 9), entry(20, 4)])); h.unmount();
});

test("Ошибка проверки сохранения оставляет запрет на запись и не теряет цель", async () => {
  const h = harness(); await opened(h); await h.click(ADD); await respond(h, 0, plan());
  await respond(h, 1, Error("lost"), true); await h.click(CHECK); await respond(h, 2, Error("offline"), true);
  assert.equal(h.field("День").props.disabled, true); assert.equal(h.field("День").props.value, DAY);
  await h.click(CHECK); assert.equal(h.requests[3].init.method, undefined); h.unmount();
});

for (const status of [401, 403, 422]) test("Явный отказ API не считается неизвестной записью: " + status, async () => {
  const h = harness(); await opened(h); await h.click(ADD); await respond(h, 0, plan());
  await respond(h, 1, new ApiError("synthetic reject", status), true);
  assert.equal(h.button(ADD).props.disabled, false); assert.equal(h.field("День").props.disabled, false);
  if (status === 422) assert.match(h.html(), /Не удалось изменить меню. synthetic reject/);
  assert.equal(h.requests.length, 2); h.unmount();
});

test("При смене аккаунта старое место скрывается ещё до выполнения эффекта", async () => {
  const h = harness(); await opened(h); const oldAction = h.button(ADD).props.onClick;
  h.update({ token: "owner-b" });
  assert.equal(h.button("В меню недели").props.disabled, true);
  assert.doesNotMatch(h.html(), /type="date"/);
  oldAction(); await h.settle(); assert.equal(h.requests.length, 0); h.unmount();
});

test("Сообщение валидации выводится текстом, без исполнения разметки", async () => {
  const h = harness(); await opened(h); await h.click(ADD); await respond(h, 0, plan());
  await respond(h, 1, new ApiError("Уберите запись <img src=x onerror=alert(1)>", 422), true);
  assert.match(h.html(), /&lt;img/); assert.doesNotMatch(h.html(), /<img/); h.unmount();
});

test("Ложное подтверждение состава оставляет только проверку сохранения", async () => {
  const h = harness(); await opened(h); await h.click(ADD); await respond(h, 0, plan());
  await respond(h, 1, plan(1, [entry(7, 8)]));
  assert.equal(h.button(CHECK).props.disabled, false); assert.equal(h.requests.length, 2); h.unmount();
});

for (const change of [{ token: "owner-b" }, { recipeId: 12 }, { disabled: true }, { saved: false }]) {
  test("Смена контекста отменяет чтение и не запускает запись: " + JSON.stringify(change), async () => {
    const h = harness(); await opened(h); await h.click(ADD); const old = h.requests[0];
    h.update(change); await h.settle(); assert.equal(old.init.signal.aborted, true);
    await respond(h, 0, plan(3, [entry(20, 15)]));
    assert.equal(h.requests.length, 1); assert.doesNotMatch(h.html(), /Добавлено в меню|Проверить сохранение/); h.unmount();
  });
}

test("Поздний ответ записи старого аккаунта не подтверждает меню нового", async () => {
  const h = harness(); await opened(h); await h.click(ADD); await respond(h, 0, plan());
  const old = h.requests[1]; h.update({ token: "owner-b" }); await h.settle();
  h.update({ token: "owner-a" }); await h.settle();
  await respond(h, 1, plan(1, [entry(7, 9)]));
  assert.equal(old.init.signal.aborted, true); assert.doesNotMatch(h.html(), /Добавлено в меню/);
  await opened(h); await h.click(ADD); assert.equal(h.requests[2].token, "owner-a"); h.unmount();
});

test("Закрытие страницы и внешняя смена сессии отсекают поздний GET", async () => {
  for (const mode of ["unmount", "session"]) {
    const h = harness(); await opened(h); await h.click(ADD);
    if (mode === "unmount") h.unmount(); else h.session("owner-b");
    await respond(h, 0, plan()); assert.equal(h.requests.length, 1);
    if (mode !== "unmount") h.unmount();
  }
});

test("Пустые или дробные поля блокируют действие до обращения к API", async () => {
  const h = harness(); await opened(h);
  for (const value of ["", "0", "11", "1.5"]) {
    await h.change("Количество", value); assert.equal(h.button(ADD).props.disabled, true);
  }
  await h.change("Количество", "1"); await h.change("День", "2027-02-29");
  assert.equal(h.button(ADD).props.disabled, true); assert.equal(h.requests.length, 0); h.unmount();
});

test("SSR показывает только кнопку, без даты, сети и содержимого меню", () => {
  const Component = load("RecipeWeekPlanner.tsx", { react: React, "./week-menu": menu,
    "./week-account": account, "./recipe-week": planning, "./library-filters": filters,
    "./api": { ApiError, api: () => assert.fail("HTTP при SSR") } }).default;
  const html = renderToStaticMarkup(React.createElement(Component, { token: "synthetic-token", recipeId: 9, saved: true, disabled: false }));
  assert.match(html, /aria-expanded="false"/); assert.doesNotMatch(html, /synthetic-token|type="date"/);
});
