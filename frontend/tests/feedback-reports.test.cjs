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
  const source = readFileSync(path.join(__dirname, "../app", filename), "utf8");
  const output = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const exports = {};
  vm.runInNewContext(output, { exports, Error, AbortController, URL, URLSearchParams, ...globals,
    require(name) {
      if (Object.hasOwn(dependencies, name)) return dependencies[name];
      if (name === "react" || name === "react/jsx-runtime") return require(name);
      if (name === "next/link") return { default: ({ children, ...props }) => React.createElement("a", props, children) };
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  return exports;
}
const helpers = load("feedback-reports.ts");
const plain = (value) => JSON.parse(JSON.stringify(value));
const FILTERS = { kind: "all", processing_status: "all", page: 1 };
function item(changes = {}) {
  return { id: 11, kind: "problem", comment: "Синтетическое обращение\nНовая строка", created_at: "2026-12-22T12:00:00.123456Z",
    processing_status: "new", processing_updated_at: null, input_attached: false, ...changes };
}
function page(changes = {}) {
  return { items: [item()], total: 1, page: 1, page_size: 20, retention_days: 30, ...changes };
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
const View = load("FeedbackReports.tsx", {
  "./api": { ApiError, api: () => assert.fail("View не вызывает API") }, "./feedback-reports": helpers,
  "next/navigation": {},
}).FeedbackReportsView;
function view(state, changes = {}) {
  return View({ state, applied: FILTERS, draft: FILTERS, onDraft() {}, onApply() {}, onReset() {},
    onPage() {}, onRefresh() {}, onNew() {}, onLogin() {}, ...changes });
}

test("Фильтры и страницы сериализуются по закрытому контракту и переживают URL", () => {
  const params = new URLSearchParams("kind=problem&status=in_progress&page=2");
  const filters = helpers.readFeedbackFilters(params);
  assert.deepEqual(plain(filters), { kind: "problem", processing_status: "in_progress", page: 2 });
  assert.equal(helpers.feedbackPagePath(filters), "/feedback?kind=problem&status=in_progress&page=2");
  assert.equal(helpers.feedbackApiPath(filters), "/api/feedback/mine?page=2&page_size=20&kind=problem&processing_status=in_progress");
  assert.deepEqual(plain(helpers.readFeedbackFilters(new URLSearchParams("kind=private&status=received&page=-1"))), FILTERS);
  for (const value of ["0", "5001", "1.5", "NaN", "synthetic-private-value"]) {
    assert.equal(helpers.readFeedbackFilters(new URLSearchParams({ page: value })).page, 1);
  }
  assert.equal(helpers.feedbackPagePath(FILTERS), "/feedback");
});

test("Декодер сохраняет Unicode и время, копирует только закрытые поля", () => {
  const value = page({ items: [item({ comment: "🍲".repeat(2000), input_attached: true })] });
  const decoded = helpers.decodeFeedbackPage(value, FILTERS);
  assert.equal(decoded.items[0].comment, "🍲".repeat(2000));
  assert.equal(decoded.items[0].created_at, value.items[0].created_at);
  value.items[0].comment = "Изменённый внешний объект";
  assert.equal(decoded.items[0].comment, "🍲".repeat(2000));
  assert.deepEqual(Object.keys(decoded.items[0]).sort(), ["id", "kind", "comment", "created_at", "processing_status", "processing_updated_at", "input_attached"].sort());
  assert.equal(helpers.decodeFeedbackPage(page({ items: [], total: 0 }), FILTERS).total, 0);
});

test("Повреждённые или расширенные ответы не становятся пустым списком и не раскрываются", () => {
  const cases = [
    (value) => { value.total = null; }, (value) => { value.total = -1; }, (value) => { value.total = 5001; },
    (value) => { value.page = 2; }, (value) => { value.page_size = 50; },
    (value) => { value.retention_days = 0; }, (value) => { value.items = {}; },
    (value) => { value.user_id = "synthetic-private-owner"; },
    (value) => { value.items[0].input_json = "synthetic-private-input"; },
    (value) => { value.items[0].user_id = "synthetic-private-owner"; },
    (value) => { value.items[0].request_id = "synthetic-private-request"; },
    (value) => { value.items[0].id = 0; }, (value) => { value.items[0].id = Number.MAX_SAFE_INTEGER + 1; },
    (value) => { value.items[0].kind = "other"; }, (value) => { value.items[0].processing_status = "received"; },
    (value) => { value.items[0].input_attached = "false"; }, (value) => { value.items[0].comment = ""; },
    (value) => { value.items[0].comment = "я".repeat(2001); },
    (value) => { value.items[0].created_at = "2026-02-31T12:00:00Z"; },
    (value) => { value.items[0].created_at = "2026-12-22T12:00:00"; },
    (value) => { value.items[0].processing_updated_at = "synthetic-private-date"; },
    (value) => { value.items.push({ ...value.items[0] }); value.total = 2; },
    (value) => { value.items = Array.from({ length: 21 }, (_, i) => item({ id: i + 1 })); value.total = 21; },
  ];
  for (const change of cases) {
    const value = page(); change(value);
    assert.throws(() => helpers.decodeFeedbackPage(value, FILTERS), (error) => {
      assert.equal(error.message, "Некорректный список обращений."); return true;
    });
  }
  assert.throws(() => helpers.decodeFeedbackPage(page(), { ...FILTERS, processing_status: "closed" }), /Некорректный список/);
  assert.throws(() => helpers.decodeFeedbackPage(page(), { ...FILTERS, kind: "feedback" }), /Некорректный список/);
});

test("Состояние предыдущего аккаунта, запроса или ревизии скрывается до эффекта", () => {
  const state = { owner: "old-owner", query: "/old", revision: 1, status: "ready", data: page() };
  for (const args of [["other", "/old", 1], ["old-owner", "/new", 1], ["old-owner", "/old", 2], ["", "/old", 1]]) {
    assert.deepEqual(plain(helpers.visibleFeedbackState(state, ...args)), { status: "loading" });
  }
  assert.equal(helpers.visibleFeedbackState(state, "old-owner", "/old", 1).data, state.data);
});

test("Страница показывает понятные статусы и безопасный полный комментарий", () => {
  const data = page({ items: [
    item({ id: 1, comment: '<img src=x onerror="synthetic()">\nПродолжение' }),
    item({ id: 2, processing_status: "in_progress", processing_updated_at: "2026-12-22T12:01:00Z", input_attached: true }),
    item({ id: 3, kind: "feedback", processing_status: "closed" }),
  ], total: 3 });
  const tree = view({ status: "ready", data });
  const html = renderToStaticMarkup(tree);
  assert.match(html, /Мои обращения/); assert.match(html, /Статус: Принято/); assert.match(html, /Статус: В работе/); assert.match(html, /Статус: Закрыто/);
  assert.match(html, /&lt;img/); assert.doesNotMatch(html, /<img|synthetic-private-owner|input_json/);
  assert.match(html, /Текст обращения/); assert.match(html, /К сообщению был приложен ввод/);
  assert.equal(walk(tree).filter((node) => node.type === "details").length, 3);
  const labels = walk(tree).filter((node) => node.type === "label").map((node) => node.props.htmlFor);
  assert.deepEqual(labels, ["my-feedback-kind", "my-feedback-status"]);
  assert.equal(walk(tree).find((node) => node.type === "h1").props.tabIndex, -1);
});

test("Загрузка и отказ не показывают данные; фильтры остаются доступными", () => {
  for (const state of [{ status: "loading" }, { status: "error", authRequired: false }, { status: "error", authRequired: true }]) {
    const tree = view(state), html = renderToStaticMarkup(tree);
    assert.doesNotMatch(html, /Синтетическое обращение|Найдено: 0|Обращение №/);
    assert.equal(walk(tree).filter((node) => node.type === "select" && node.props.disabled).length, 0);
  }
  assert.match(renderToStaticMarkup(view({ status: "error", authRequired: true })), /Войти снова/);
  assert.match(renderToStaticMarkup(view({ status: "ready", data: page({ items: [], total: 0 }) })), /Гостевые сообщения/);
});

test("Выход за последнюю страницу предлагает первую и сохраняет фильтры", () => {
  const visited = [];
  const tree = view({ status: "ready", data: page({ items: [], total: 5, page: 4 }) }, {
    applied: { ...FILTERS, page: 4 }, onPage: (page) => visited.push(page),
  });
  const first = walk(tree).find((node) => node.type === "button" && text(node) === "На первую страницу");
  assert.ok(first); first.props.onClick(); assert.deepEqual(visited, [1]);
  assert.equal(walk(tree).find((node) => node.type === "button" && text(node) === "Дальше").props.disabled, true);
});

// Контроллер выполняется настоящими hooks/обработчиками с моделью DOM, без браузера и сети.
function harness(initial = {}) {
  const calls = [], slots = [], pending = new Map(), navigations = [], focuses = [], logins = [];
  const storage = new Map([["smartbite-token", initial.token || "owner-a"]]);
  let props = { token: initial.token || "owner-a", onNew: () => { newReports++; }, onLogin: (owner) => logins.push(owner) };
  let search = new URL(initial.url || "/feedback", "https://synthetic.example.test").search, cursor = 0;
  let tree, dirty = false, writes = 0, newReports = 0;
  const changed = (a, b) => !a || a.length !== b.length || a.some((value, i) => !Object.is(value, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const index = cursor++, slot = slots[index] || (slots[index] = { value: typeof initial === "function" ? initial() : initial });
      return [slot.value, (update) => { const value = typeof update === "function" ? update(slot.value) : update;
        if (!Object.is(value, slot.value)) { slot.value = value; dirty = true; writes++; } }];
    },
    useRef(initial) { const index = cursor++; return (slots[index] || (slots[index] = { ref: { current: initial } })).ref; },
    useEffect(effect, deps) {
      const index = cursor++, slot = slots[index] || (slots[index] = {}); slot.effect = effect;
      if (changed(slot.deps, deps)) { slot.deps = deps; pending.set(index, effect); }
    },
  };
  const Component = load("FeedbackReports.tsx", {
    react: hooks, "./feedback-reports": helpers,
    "next/navigation": { useRouter: () => ({ replace: (href, options) => navigations.push({ href, scroll: options.scroll }) }),
      useSearchParams: () => new URLSearchParams(search) },
    "./api": { ApiError, api(url, init, token) {
      return new Promise((resolve, reject) => calls.push({ url, init, token, resolve, reject }));
    } },
  }, { window: { sessionStorage: { getItem: (key) => storage.get(key) ?? null } },
    document: { getElementById: (id) => ({ focus: (options) => focuses.push({ id, preventScroll: options.preventScroll }) }) },
  }).default;
  function render() {
    cursor = 0; dirty = false;
    const element = Component(props); tree = element.type(element.props); return tree;
  }
  async function settle() {
    let idle = 0;
    for (let turn = 0; turn < 50; turn++) {
      let work = false;
      if (dirty || !tree) { render(); work = true; }
      if (pending.size) { const effects = [...pending.entries()]; pending.clear(); work = true;
        for (const [index, effect] of effects) { slots[index].cleanup?.(); slots[index].cleanup = effect(); } }
      await Promise.resolve();
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 4) return;
    }
    assert.fail("Цикл render/effect не завершился");
  }
  const h = {
    calls, storage, navigations, focuses, logins, render, settle,
    get writes() { return writes; }, get newReports() { return newReports; },
    html: () => renderToStaticMarkup(tree),
    button(label) { const node = walk(tree).find((node) => node.type === "button" && text(node) === label); assert.ok(node, label); return node; },
    async click(label) { const node = h.button(label); assert.ok(!node.props.disabled); node.props.onClick?.(); await settle(); },
    async select(id, value) { const node = walk(tree).find((node) => node.type === "select" && node.props.id === id); assert.ok(node); node.props.onChange({ target: { value } }); await settle(); },
    async apply() { const form = walk(tree).find((node) => node.type === "form"); form.props.onSubmit({ preventDefault() {} }); await settle(); },
    async navigate(url) { search = new URL(url, "https://synthetic.example.test").search; render(); await settle(); },
    async resolve(index, value) { calls[index].resolve(value); await settle(); },
    async reject(index, error) { calls[index].reject(error); await settle(); },
    renderOnly(changes) { props = { ...props, ...changes }; if (changes.token) storage.set("smartbite-token", changes.token); return render(); },
    async strictReplay() { for (const slot of slots) slot?.cleanup?.(); for (const slot of slots) if (slot?.effect) slot.cleanup = slot.effect(); await settle(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
  render(); return h;
}
async function ready(initial) { const h = harness(initial); await h.settle(); return h; }

test("Открытие делает только свой GET, фокус не перехватывается ответом", async () => {
  const h = await ready();
  assert.equal(h.calls.length, 1); assert.equal(h.calls[0].url, "/api/feedback/mine?page=1&page_size=20");
  assert.equal(h.calls[0].token, "owner-a"); assert.equal(h.calls[0].init.signal.aborted, false);
  assert.deepEqual(h.focuses, [{ id: "my-feedback-title", preventScroll: true }]);
  await h.resolve(0, page()); assert.match(h.html(), /Синтетическое обращение/);
  assert.equal(h.focuses.length, 1); h.unmount();
});

test("Применение/сброс/пагинация следуют URL и отменяют прежний запрос", async () => {
  const h = await ready(); await h.resolve(0, page());
  await h.select("my-feedback-kind", "problem"); await h.select("my-feedback-status", "closed");
  assert.equal(h.calls.length, 1); await h.apply();
  assert.deepEqual(h.navigations.at(-1), { href: "/feedback?kind=problem&status=closed", scroll: false });
  await h.navigate(h.navigations.at(-1).href);
  assert.equal(h.calls[0].init.signal.aborted, true); assert.doesNotMatch(h.html(), /Синтетическое обращение/);
  assert.match(h.calls[1].url, /kind=problem&processing_status=closed/);
  await h.resolve(1, page({ total: 21, items: Array.from({ length: 20 }, (_, i) => item({ id: i + 1, processing_status: "closed" })) }));
  await h.click("Дальше"); assert.match(h.navigations.at(-1).href, /status=closed&page=2/);
  await h.navigate(h.navigations.at(-1).href);
  await h.resolve(2, page({ page: 2, total: 21, items: [item({ id: 21, processing_status: "closed" })] }));
  assert.equal(h.button("Дальше").props.disabled, true);
  await h.click("Сбросить"); assert.deepEqual(h.navigations.at(-1), { href: "/feedback", scroll: false }); h.unmount();
});

test("Новая сессия скрывает прежние данные до эффекта и не разбирает поздний ответ", async () => {
  const h = await ready(); const oldAction = h.button("Новое обращение").props.onClick;
  h.renderOnly({ token: "owner-b" }); assert.doesNotMatch(h.html(), /Синтетическое обращение/);
  const writes = h.writes; oldAction(); assert.equal(h.writes, writes); assert.equal(h.newReports, 0);
  let accessed = 0;
  const privateValue = { get items() { accessed++; throw new Error("Нельзя читать старый ответ"); } };
  h.calls[0].resolve(privateValue); await h.settle();
  assert.equal(accessed, 0); assert.equal(h.calls[0].init.signal.aborted, true);
  assert.equal(h.calls[1].token, "owner-b"); await h.resolve(1, page({ items: [item({ comment: "Сообщение второго" })] }));
  assert.match(h.html(), /Сообщение второго/); assert.doesNotMatch(h.html(), /Нельзя читать старый/); h.unmount();
});

test("После ухода поздний ответ и старые кнопки ничего не меняют", async () => {
  const h = await ready(); const oldNew = h.button("Новое обращение").props.onClick;
  h.unmount(); const writes = h.writes;
  await h.resolve(0, page()); oldNew(); await h.settle();
  assert.equal(h.calls[0].init.signal.aborted, true); assert.equal(h.writes, writes); assert.equal(h.newReports, 0);
});

test("StrictMode отменяет прежний GET, актуальный ответ остаётся доступен", async () => {
  const h = await ready(); await h.strictReplay();
  assert.equal(h.calls.length, 2); assert.equal(h.calls[0].init.signal.aborted, true);
  await h.resolve(0, page({ items: [item({ comment: "Поздний старый ответ" })] }));
  assert.doesNotMatch(h.html(), /Поздний старый ответ/);
  await h.resolve(1, page()); assert.match(h.html(), /Синтетическое обращение/); h.unmount();
});

test("Ошибка не стирается в ноль; явное обновление получает новый статус", async () => {
  const h = await ready(); await h.reject(0, new ApiError("synthetic-private-error", 503));
  assert.match(h.html(), /Не удалось загрузить/); assert.doesNotMatch(h.html(), /synthetic-private-error|Найдено: 0/);
  await h.click("Повторить"); await h.resolve(1, page({ items: [item({ processing_status: "in_progress" })] }));
  assert.match(h.html(), /Статус: В работе/);
  await h.click("Обновить список"); assert.doesNotMatch(h.html(), /Синтетическое обращение/);
  await h.resolve(2, page({ items: [item({ processing_status: "closed" })] })); assert.match(h.html(), /Статус: Закрыто/); h.unmount();
});

test("Истёкшая сессия предлагает вход, старый callback не затрагивает другую сессию", async () => {
  const h = await ready(); await h.reject(0, new ApiError("synthetic-private-auth", 401));
  const login = h.button("Войти снова").props.onClick;
  await h.click("Войти снова"); assert.deepEqual(h.logins, ["owner-a"]);
  h.storage.set("smartbite-token", "owner-b"); login(); await h.settle();
  assert.deepEqual(h.logins, ["owner-a"]); assert.equal(h.button("Новое обращение").props.disabled, true); h.unmount();
});

test("Новый профиль показывает явную несабмитную кнопку своих обращений", () => {
  let visits = 0, saved = 0;
  const module = load("ProfilePage.tsx", { react: { ...React, useEffect() {}, useState: (value) => [value, () => {}] },
    "./ExclusionPreview": { default: () => null } });
  const props = { profile: module.EMPTY_PROFILE, providers: [], healthContextAvailable: false,
    onSave: () => { saved++; return Promise.resolve(); }, onDelete: () => Promise.resolve(), onLogout() {}, loading: false,
    onViewFeedback: () => { visits++; } };
  const tree = module.default(props);
  const button = walk(tree).find((node) => node.type === "button" && text(node) === "Мои обращения");
  assert.ok(button); assert.equal(button.props.type, "button"); button.props.onClick();
  assert.equal(visits, 1); assert.equal(saved, 0);
  const busy = module.default({ ...props, loading: true });
  assert.equal(walk(busy).find((node) => node.type === "button" && text(node) === "Мои обращения").props.disabled, true);
});

test("SSR контроллера не читает DOM/хранилище и не раскрывает token", () => {
  const Component = load("FeedbackReports.tsx", {
    "./api": { ApiError, api: () => assert.fail("SSR API") }, "./feedback-reports": helpers,
    "next/navigation": { useRouter: () => ({ replace() { assert.fail("SSR navigation"); } }), useSearchParams: () => new URLSearchParams() },
  }).default;
  const html = renderToStaticMarkup(React.createElement(Component, { token: "synthetic-private-session", onNew() {}, onLogin() {} }));
  assert.match(html, /Мои обращения|Загружаем обращения/); assert.doesNotMatch(html, /synthetic-private-session/);
});
