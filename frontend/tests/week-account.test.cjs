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
  vm.runInNewContext(source, { exports, URLSearchParams, AbortController,
    ...globals, require: name => dependencies[name] ?? require(name) });
  return exports;
}
const library = load("recipe-library.ts");
const menu = load("week-menu.ts", { "./recipe-library": library });
const archive = load("week-archive.ts", { "./week-menu": menu });
const store = load("week-account.ts", { "./week-menu": menu, "./week-archive": archive });
const WEEK = "2027-01-04", NEXT = "2027-01-11";
const entry = (id = 1, rest = {}) => ({ slot: 0, id, batches: 1, done: false, ...rest });
const plan = (version = 0, entries = [], week = WEEK) => ({ week, version, entries });
const page = (items = [], next_before = null) => ({ items, next_before });
const plain = value => JSON.parse(JSON.stringify(value));
class ApiError extends Error { constructor(message, status) { super(message); this.status = status; } }

test("Контракт копии аккаунта проверяет неделю, версию, позиции и удалённые ссылки", () => {
  assert.deepEqual(plain(store.accountPlan(plan(1, [entry(null)]), WEEK)), plan(1, [entry(null)]));
  for (const value of [null, {}, plan(1, [], NEXT), plan(0, [entry()]), plan("1"),
    plan(1, [entry(), entry(2)]), plan(1, [entry(0)]), plan(1, [entry(1, { done: 1 })]),
    plan(1, [entry(1, { slot: 21 })]), plan(1, [entry(1, { batches: 11 })])]) {
    assert.throws(() => store.accountPlan(value, WEEK));
  }
  assert.deepEqual(plain(store.restoredEntries(plan(2, [entry(null), entry(3, { slot: 1 })]))), [entry(3, { slot: 1 })]);
});

test("Страницы аккаунта строго идут назад, без повторов и ложного продолжения", () => {
  const items = [{ week: NEXT, version: 1, dishes: 1 }, { week: WEEK, version: 2, dishes: 3 }];
  assert.deepEqual(plain(store.accountPage(page(items, WEEK))), page(items, WEEK));
  for (const value of [page(items, NEXT), page(items.slice().reverse()), page([items[0], items[0]]),
    page([], WEEK), page([{ ...items[0], dishes: 0 }])]) assert.throws(() => store.accountPage(value));
  assert.throws(() => store.accountPage(page(items), NEXT));
});

test("Запись передаёт ожидаемую версию один раз и подтверждает ровно отправленный план", async () => {
  const requests = [], rows = [entry()];
  const client = async (path, init) => { requests.push({ path, init }); return plan(4, rows); };
  const result = await store.writeAccountPlan(client, WEEK, 3, rows);
  assert.equal(result.version, 4); assert.equal(requests.length, 1);
  assert.equal(requests[0].path, "/api/week-plans/" + WEEK);
  assert.equal(requests[0].init.method, "PUT");
  assert.deepEqual(JSON.parse(requests[0].init.body), { expected_version: 3, entries: rows });
  await assert.rejects(() => store.writeAccountPlan(async () => plan(3, rows), WEEK, 3, rows));
  await assert.rejects(() => store.writeAccountPlan(async () => plan(4, [entry(2)]), WEEK, 3, rows));
  assert.equal(store.samePlanEntries([entry(1), entry(2, { slot: 1 })], [entry(2, { slot: 1 }), entry(1)]), true);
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

// Настоящие эффекты и обработчики; заменены только HTTP, сессия и часы React.
function harness(initial = {}) {
  const slots = [], pending = new Map(), requests = [], restored = [], prompts = [];
  let allowConfirm = true;
  let token = "owner-a", cursor = 0, dirty = true, tree;
  let props = { token, week: WEEK, rows: [entry()], active: true,
    onRestore: (...args) => restored.push(args), ...initial };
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
  const component = load("WeekAccount.tsx", { react: hooks, "./week-menu": menu, "./week-account": store,
    "./api": { ApiError, api: (url, init, account) => new Promise((resolve, reject) => requests.push({ url, init, token: account, resolve, reject })) },
  }, { sessionStorage: { getItem: () => token },
    window: { confirm: prompt => { prompts.push(prompt); return allowConfirm; } } }).default;
  function render() { cursor = 0; dirty = false; tree = component(props); }
  async function settle() {
    for (let turn = 0, idle = 0; turn < 45; turn++) {
      let work = false;
      if (dirty || !tree) { render(); work = true; }
      if (pending.size) {
        const effects = [...pending]; pending.clear(); work = true;
        for (const [index, effect] of effects) { slots[index].cleanup?.(); slots[index].cleanup = effect(); }
      }
      // Пропускаем полный оборот очереди: цепочки Promise из vm имеют отдельные микрозадачи.
      await new Promise(resolve => setImmediate(resolve));
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 5) return;
    }
    assert.fail("Эффекты аккаунтного меню не стабилизировались");
  }
  const button = label => {
    const node = walk(tree).find(n => n.type === "button" && text(n) === label);
    assert.ok(node, "Нет кнопки: " + label); return node;
  };
  return { requests, restored, prompts, settle, button, html: () => renderToStaticMarkup(tree),
    confirm(value) { allowConfirm = value; },
    select(value) { walk(tree).find(n => n.type === "select").props.onChange({ currentTarget: { value } }); },
    update(changes) { props = { ...props, ...changes }; if (changes.token) token = changes.token; render(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
}

async function opened(h, snapshot = plan(), listing = page()) {
  await h.settle();
  h.requests[0].resolve(snapshot); h.requests[1].resolve(listing); await h.settle();
}
const SAVE = "Сохранить текущую неделю в аккаунте";
const REFRESH = "Обновить список аккаунта";
const OPEN = "Открыть выбранную неделю из аккаунта";

test("Явное сохранение и два быстрых нажатия дают одну запись с ожидаемой версией", async () => {
  const h = harness(); await opened(h);
  const action = h.button(SAVE).props.onClick;
  action(); action(); await h.settle();
  assert.equal(h.requests.length, 3);
  assert.deepEqual(JSON.parse(h.requests[2].init.body), { expected_version: 0, entries: [entry()] });
  h.requests[2].resolve(plan(1, [entry()])); await h.settle();
  assert.match(h.html(), /Копия меню сохранена/);
  h.requests[3].reject(Error("synthetic list failure")); await h.settle();
  assert.match(h.html(), /Меню сохранено. Список недель пока не обновился/);
  assert.equal(h.button(SAVE).props.disabled, true);
  assert.equal(h.restored.length, 0); h.unmount();
});

test("Конфликт не повторяет запись и обновление списка не разрешает затереть чужую правку", async () => {
  const h = harness(); await opened(h);
  h.button(SAVE).props.onClick(); await h.settle();
  h.requests[2].reject(Error("conflict")); await h.settle();
  assert.match(h.html(), /Черновик остался на экране/);
  assert.equal(h.button(SAVE).props.disabled, true);
  h.button(REFRESH).props.onClick(); await h.settle();
  h.requests[3].resolve(plan(2, [entry(2)])); h.requests[4].resolve(page()); await h.settle();
  assert.equal(h.button(SAVE).props.disabled, true);
  assert.equal(h.requests.filter(r => r.init?.method === "PUT").length, 1);
  h.button(OPEN).props.onClick(); await h.settle();
  h.requests[5].resolve(plan(2, [entry(2)])); await h.settle();
  assert.deepEqual(plain(h.restored), [[WEEK, [entry(2)], 0]]); h.unmount();
});

test("После потерянного ответа чтение подтверждает записанную копию без повторного PUT", async () => {
  const h = harness(); await opened(h);
  h.button(SAVE).props.onClick(); await h.settle(); h.requests[2].reject(Error("lost reply")); await h.settle();
  h.button(REFRESH).props.onClick(); await h.settle();
  h.requests[3].resolve(plan(1, [entry()])); h.requests[4].resolve(page()); await h.settle();
  assert.match(h.html(), /совпадает с сохранённой копией/);
  h.update({ rows: [entry(1, { batches: 2 })] }); await h.settle();
  assert.equal(h.button(SAVE).props.disabled, false);
  h.button(SAVE).props.onClick(); await h.settle();
  assert.equal(JSON.parse(h.requests[5].init.body).expected_version, 1); h.unmount();
});

test("Чтение выбранной недели не переносит удалённую ссылку и сообщает её число", async () => {
  const h = harness(); await opened(h, plan(), page([{ week: NEXT, version: 1, dishes: 2 }]));
  h.select(NEXT); await h.settle(); h.button(OPEN).props.onClick(); await h.settle();
  assert.equal(h.requests[2].url, "/api/week-plans/" + NEXT);
  h.requests[2].resolve(plan(1, [entry(null), entry(5, { slot: 1 })], NEXT)); await h.settle();
  assert.deepEqual(plain(h.restored), [[NEXT, [entry(5, { slot: 1 })], 1]]); h.unmount();
});

test("Смена владельца, уход и закрытие отсекают поздние ответы аккаунтного меню", async () => {
  const h = harness(); await opened(h);
  h.button(OPEN).props.onClick(); await h.settle(); const previous = h.requests[2];
  h.update({ token: "owner-b" }); await h.settle();
  assert.equal(previous.init.signal.aborted, true);
  assert.equal(h.requests[3].token, "owner-b");
  previous.resolve(plan(1, [entry(99)])); await h.settle();
  assert.equal(h.restored.length, 0);
  h.update({ active: false }); await h.settle();
  assert.equal(h.requests[3].init.signal.aborted, true);
  h.requests[3].resolve(plan()); h.requests[4].resolve(page()); await h.settle();
  assert.equal(h.restored.length, 0); h.unmount();
});

test("Сбой чтения сохраняет черновик и разрешает явный повтор", async () => {
  const h = harness(); await h.settle(); h.requests[0].reject(Error("unavailable")); h.requests[1].resolve(page()); await h.settle();
  assert.match(h.html(), /План на экране сохранён/);
  assert.equal(h.button(SAVE).props.disabled, true);
  h.button(REFRESH).props.onClick(); await h.settle();
  h.requests[2].resolve(plan()); h.requests[3].resolve(page()); await h.settle();
  assert.equal(h.button(SAVE).props.disabled, false); h.unmount();
});

test("Явный отказ валидации оставляет возможность исправить план без чтения поверх черновика", async () => {
  const h = harness(); await opened(h);
  h.button(SAVE).props.onClick(); await h.settle();
  h.requests[2].reject(new ApiError("Уберите удалённое блюдо из плана.", 422)); await h.settle();
  assert.match(h.html(), /Уберите удалённое блюдо/);
  assert.equal(h.button(SAVE).props.disabled, false);
  assert.equal(h.requests.length, 3); h.unmount();
});

for (const clearing of [false, true]) test(clearing
  ? "Пустой локальный план на новом устройстве не очищает аккаунт без подтверждения"
  : "Другой локальный план не заменяет серверную копию без подтверждения", async () => {
  const rows = clearing ? [] : [entry(2)];
  const h = harness({ rows }); await opened(h, plan(3, [entry(1)]));
  h.confirm(false); h.button(SAVE).props.onClick(); await h.settle();
  assert.equal(h.requests.length, 2);
  assert.equal(h.button(SAVE).props.disabled, false);
  assert.match(h.prompts[0], clearing ? /Очистить/ : /Заменить/);
  h.confirm(true); h.button(SAVE).props.onClick(); await h.settle();
  assert.equal(h.requests.length, 3);
  assert.deepEqual(JSON.parse(h.requests[2].init.body), { expected_version: 3, entries: rows });
  h.requests[2].resolve(plan(4, rows)); await h.settle();
  h.requests[3].resolve(page()); await h.settle();
  assert.equal(h.button(SAVE).props.disabled, true); h.unmount();
});
