const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const crypto = require("node:crypto");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function load(file, dependencies = {}, globals = {}) {
  const source = ts.transpileModule(readFileSync(path.join(__dirname, "../app", file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(source, { exports, URLSearchParams, AbortController, TextEncoder,
    ...globals, require: name => dependencies[name] ?? require(name) });
  return exports;
}
const library = load("recipe-library.ts");
const menu = load("week-menu.ts", { "./recipe-library": library });
const shopping = load("shopping-list.ts");
const book = load("menu-book.ts", { "./week-menu": menu });
const archive = load("week-archive.ts", { "./week-menu": menu });
const plain = value => JSON.parse(JSON.stringify(value));
const recipe = (id, title = "Рис из всей книги") => ({ id, title, is_saved: true,
  ingredients: [{ name: "рис", quantity: "100 г" }], steps: [], availability: "available" });
function result(items) { return { items, total: items.length, page: 1, pages: 1, page_size: 50 }; }
function walk(node) {
  if (Array.isArray(node)) return node.flatMap(walk);
  return React.isValidElement(node) ? [node, ...walk(node.props.children)] : [];
}
function text(node) {
  if (node == null || typeof node === "boolean") return "";
  if (Array.isArray(node)) return node.map(text).join("");
  return React.isValidElement(node) ? text(node.props.children) : String(node);
}

// Реальные эффекты и обработчики Planner; HTTP, часы и хранилище заменены.
function harness() {
  const slots = [], pending = new Map(), requests = [], timers = new Map(), storage = new Map();
  const session = new Map([["smartbite-token", "owner-a"], ["smartbite-email", "a@example.invalid"]]);
  const listeners = new Set();
  const storageApi = { get length() { return storage.size; }, key: i => [...storage.keys()][i] ?? null,
    getItem: key => storage.get(key) ?? null, setItem: (key, value) => storage.set(key, value), removeItem: key => storage.delete(key) };
  let allowConfirm = true;
  let props = { token: "owner-a", active: true, onOpen() {} };
  let cursor = 0, dirty = true, tree, nextTimer = 0;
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
  const component = load("WeekMenu.tsx", {
    react: hooks, "./recipe-library": library, "./week-menu": menu, "./shopping-list": shopping,
    "./menu-book": book, "./week-archive": archive, "./RecipeIngredients": { default: () => null },
    "./WeekAccount": { default: () => null },
    "./api": { api: (url, init, token) => new Promise((resolve, reject) => requests.push({ url, init, token, resolve, reject })) },
  }, {
    sessionStorage: { getItem: key => session.get(key) ?? null },
    localStorage: storageApi,
    crypto: { subtle: { digest: async (_, bytes) => Uint8Array.from(crypto.createHash("sha256").update(bytes).digest()).buffer } },
    window: { confirm: () => allowConfirm,
      addEventListener: (type, callback) => { if (type === "storage") listeners.add(callback); },
      removeEventListener: (type, callback) => { if (type === "storage") listeners.delete(callback); } },
    setTimeout: fn => { const id = ++nextTimer; timers.set(id, fn); return id; }, clearTimeout: id => timers.delete(id),
  }).Planner;
  function render() { cursor = 0; dirty = false; tree = component(props); return tree; }
  async function settle() {
    for (let turn = 0, idle = 0; turn < 45; turn++) {
      let work = false;
      if (dirty || !tree) { render(); work = true; }
      if (pending.size) {
        const effects = [...pending]; pending.clear(); work = true;
        for (const [index, effect] of effects) { slots[index].cleanup?.(); slots[index].cleanup = effect(); }
      }
      await Promise.resolve();
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 5) return;
    }
    assert.fail("Эффекты меню не стабилизировались");
  }
  render();
  const button = label => {
    const node = walk(tree).find(n => n.type === "button" && text(n) === label);
    assert.ok(node, "Нет кнопки: " + label); return node;
  };
  const field = label => {
    const node = walk(tree).find(n => n.type === "label" && text(n).startsWith(label));
    assert.ok(node, "Нет поля: " + label);
    return walk(node).find(n => ["select", "input"].includes(n.type));
  };
  return { requests, storage, session, settle, button, field,
    get tree() { return tree; }, html: () => renderToStaticMarkup(tree),
    update(changes) { props = { ...props, ...changes }; render(); },
    submit() { walk(tree).find(n => n.type === "form").props.onSubmit({ preventDefault() {} }); },
    confirm(value) { allowConfirm = value; },
    storageChanged(key) { for (const listener of [...listeners]) listener({ key, storageArea: storageApi }); },
    get listenerCount() { return listeners.size; },
    expire() { const queued = [...timers.values()]; timers.clear(); for (const timer of queued) timer(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
}

test("Из второй страницы книги добавляем блюдо в неделю и сохраняем план", async () => {
  const h = harness(); await h.settle();
  h.requests[0].resolve({ ...result(Array.from({ length: 50 }, (_, i) => recipe(i + 1, "Блюдо " + i))), total: 51, pages: 2 });
  await h.settle();
  assert.match(h.html(), /50 из 51/);
  h.requests[1].resolve({ ...result([recipe(51)]), total: 51, page: 2, pages: 2 });
  await h.settle();
  assert.match(h.html(), /Доступно для меню: 51/);
  h.field("Из избранного").props.onChange({ target: { value: "51" } }); await h.settle();
  h.button("Добавить").props.onClick(); await h.settle();
  h.button("Сохранить на устройстве").props.onClick(); await h.settle();
  const stored = [...h.storage.values()].map(raw => JSON.parse(raw));
  assert.deepEqual(plain(stored), [[{ slot: 0, id: 51, batches: 1, done: false }]]);
  assert.match(h.html(), /Меню сохранено на устройстве/); h.unmount();
});

test("Копия аккаунта открывается только явно, повторно читает рецепт и не записывается локально сама", async () => {
  const h = harness(); await h.settle();
  h.requests[0].resolve(result([])); await h.settle();
  const panel = walk(h.tree).find(node => typeof node.props.onRestore === "function");
  assert.ok(panel);
  panel.props.onRestore("2027-01-11", [{ slot: 2, id: 77, batches: 2, done: true }], 1);
  await h.settle();
  const request = h.requests.find(row => row.url === "/api/recipes/77");
  assert.ok(request); assert.equal(request.token, "owner-a");
  request.resolve(recipe(77, "Заново проверенное блюдо")); await h.settle();
  assert.match(h.html(), /Заново проверенное блюдо/);
  assert.match(h.html(), /Удалённые рецепты не перенесены: 1/);
  assert.equal(h.storage.size, 0);
  h.button("Сохранить на устройстве").props.onClick(); await h.settle();
  assert.equal(h.storage.size, 1);
  assert.deepEqual(JSON.parse([...h.storage.values()][0]), [{ slot: 2, id: 77, batches: 2, done: true }]);
  h.unmount();
});

test("Отмена открытия копии аккаунта оставляет несохранённый локальный план", async () => {
  const h = harness(); await h.settle(); h.requests[0].resolve(result([recipe(1)])); await h.settle();
  h.field("Из избранного").props.onChange({ target: { value: "1" } }); await h.settle();
  h.button("Добавить").props.onClick(); await h.settle();
  h.confirm(false);
  const panel = walk(h.tree).find(node => typeof node.props.onRestore === "function");
  panel.props.onRestore("2027-01-11", [], 0); await h.settle();
  assert.match(h.html(), /Рис из всей книги/);
  assert.doesNotMatch(h.html(), /Открыта копия аккаунта/);
  assert.equal(h.requests.length, 1); h.unmount();
});

test("Поиск меню отменяет старую загрузку и не показывает её поздний ответ", async () => {
  const h = harness(); await h.settle(); const previous = h.requests[0];
  h.field("Найти в книге для меню").props.onChange({ currentTarget: { value: "  суп  " } }); await h.settle();
  h.submit(); await h.settle();
  assert.equal(previous.init.signal.aborted, true);
  assert.equal(new URL(h.requests[1].url, "https://smartbite.invalid").searchParams.get("q"), "суп");
  h.requests[1].resolve(result([recipe(12, "Новый суп")])); await h.settle();
  previous.resolve(result([recipe(1, "Поздний старый результат")])); await h.settle();
  assert.match(h.html(), /Новый суп/); assert.doesNotMatch(h.html(), /Поздний старый/);
  h.button("Вся книга").props.onClick(); await h.settle();
  assert.equal(new URL(h.requests[2].url, "https://smartbite.invalid").searchParams.has("q"), false);
  h.unmount();
});

test("Смена владельца и закрытие меню отсекают прежние HTTP-ответы", async () => {
  const h = harness(); await h.settle(); const previous = h.requests[0];
  h.session.set("smartbite-token", "owner-b"); h.session.set("smartbite-email", "b@example.invalid");
  h.update({ token: "owner-b" }); await h.settle();
  assert.equal(previous.init.signal.aborted, true);
  assert.equal(h.requests[1].token, "owner-b");
  previous.resolve(result([recipe(1, "Данные первого владельца")])); await h.settle();
  assert.doesNotMatch(h.html(), /Данные первого/);
  h.update({ active: false }); await h.settle();
  assert.equal(h.requests[1].init.signal.aborted, true);
  h.requests[1].resolve(result([recipe(2, "Ответ закрытого меню")])); await h.settle();
  assert.doesNotMatch(h.html(), /Ответ закрытого/);
  h.update({ active: true }); await h.settle();
  assert.equal(h.requests.length, 3); h.unmount();
});

test("Обрыв обновления книги сохраняет несохранённый план и разрешает повтор", async () => {
  const h = harness(); await h.settle();
  h.requests[0].resolve(result([recipe(8)])); await h.settle();
  h.field("Из избранного").props.onChange({ target: { value: "8" } }); await h.settle();
  h.button("Добавить").props.onClick(); await h.settle();
  h.button("Обновить книгу").props.onClick(); await h.settle();
  h.requests[1].reject(Error("Синтетический обрыв")); await h.settle();
  assert.match(h.html(), /Не удалось загрузить книгу/);
  assert.match(h.html(), /Сейчас есть несохранённые изменения/);
  h.button("Сохранить на устройстве").props.onClick(); await h.settle();
  assert.equal(JSON.parse([...h.storage.values()][0])[0].id, 8);
  h.button("Обновить книгу").props.onClick(); await h.settle();
  h.requests[2].resolve(result([recipe(9, "Повтор удался")])); await h.settle();
  assert.match(h.html(), /Повтор удался/); h.unmount();
});

test("Общий срок загрузки отменяет запрос и показывает возможность повтора", async () => {
  const h = harness(); await h.settle(); h.expire();
  assert.equal(h.requests[0].init.signal.aborted, true);
  h.requests[0].reject(Error("Отменено")); await h.settle();
  assert.match(h.html(), /слишком долго/);
  assert.equal(h.button("Добавить").props.disabled, true);
  h.button("Обновить книгу").props.onClick(); await h.settle();
  assert.equal(h.requests.length, 2); h.unmount();
});

function ownerPrefix(email = "a@example.invalid") {
  return "smartbite-week-v1:" + crypto.createHash("sha256").update("smartbite-week:" + email).digest("hex") + ":";
}

test("Из списка открываем старую неделю и копируем вперёд без отметок о готовке", async () => {
  const h = harness();
  const previous = menu.shift(menu.monday(new Date()), -14);
  const saved = [{ slot: 2, id: 40, batches: 2, done: true }];
  h.storage.set(ownerPrefix() + previous, JSON.stringify(saved));
  await h.settle(); h.requests[0].resolve(result([recipe(40)])); await h.settle();
  const picker = h.field("Сохранённые недели");
  assert.ok(walk(picker).some(node => node.props.value === previous));
  picker.props.onChange({ currentTarget: { value: previous } }); await h.settle();
  assert.equal(h.requests.at(-1).url, "/api/recipes/40");
  h.requests.at(-1).resolve(recipe(40)); await h.settle();
  assert.equal(h.field("Любой день нужной недели").props.value, previous);
  h.button("Скопировать на следующую неделю").props.onClick(); await h.settle();
  const copied = JSON.parse(h.storage.get(ownerPrefix() + menu.shift(previous, 7)));
  assert.deepEqual(copied, [{ ...saved[0], done: false }]);
  assert.deepEqual(JSON.parse(h.storage.get(ownerPrefix() + previous)), saved);
  assert.ok(walk(h.field("Сохранённые недели")).some(node => node.props.value === menu.shift(previous, 7)));
  h.unmount(); assert.equal(h.listenerCount, 0);
});

test("Переходим к произвольной дате и возвращаемся к текущей неделе", async () => {
  const h = harness(); await h.settle(); h.requests[0].resolve(result([])); await h.settle();
  const current = menu.monday(new Date()), target = menu.shift(current, 21);
  h.field("Любой день нужной недели").props.onChange({ currentTarget: { value: menu.shift(target, 2) } }); await h.settle();
  h.button("Открыть неделю").props.onClick(); await h.settle();
  assert.equal(h.field("Любой день нужной недели").props.value, target);
  h.button("Текущая неделя").props.onClick(); await h.settle();
  assert.equal(h.field("Любой день нужной недели").props.value, current);
  h.field("Любой день нужной недели").props.onChange({ currentTarget: { value: "2027-02-29" } }); await h.settle();
  h.button("Открыть неделю").props.onClick(); await h.settle();
  assert.match(h.html(), /Выберите существующую дату/); h.unmount();
});

test("Отмена перехода сохраняет черновик, а другая вкладка не перезаписывается", async () => {
  const h = harness(); await h.settle(); h.requests[0].resolve(result([recipe(8)])); await h.settle();
  h.field("Из избранного").props.onChange({ target: { value: "8" } }); await h.settle();
  h.button("Добавить").props.onClick(); await h.settle(); h.confirm(false);
  const week = menu.monday(new Date());
  h.field("Любой день нужной недели").props.onChange({ currentTarget: { value: menu.shift(week, 7) } }); await h.settle();
  h.button("Открыть неделю").props.onClick(); await h.settle();
  assert.match(h.html(), /Сейчас есть несохранённые изменения/);
  const key = ownerPrefix() + week;
  const foreignUpdate = JSON.stringify([{ slot: 4, id: 99, batches: 1, done: true }]);
  h.storage.set(key, foreignUpdate); h.storageChanged(key); await h.settle();
  assert.match(h.html(), /изменилась в другой вкладке/);
  h.button("Сохранить на устройстве").props.onClick(); await h.settle();
  assert.equal(h.storage.get(key), foreignUpdate);
  assert.match(h.html(), /Здесь он не перезаписан/); h.unmount();
});

test("Архив нового аккаунта не показывает недели прежнего владельца", async () => {
  const h = harness();
  h.storage.set(ownerPrefix() + "2025-01-06", JSON.stringify([{ slot: 0, id: 8, batches: 1, done: false }]));
  h.storage.set(ownerPrefix("b@example.invalid") + "2025-02-03", JSON.stringify([{ slot: 0, id: 9, batches: 1, done: false }]));
  await h.settle(); h.requests[0].resolve(result([])); await h.settle();
  assert.ok(walk(h.field("Сохранённые недели")).some(node => node.props.value === "2025-01-06"));
  h.session.set("smartbite-token", "owner-b"); h.session.set("smartbite-email", "b@example.invalid");
  h.update({ token: "owner-b" });
  assert.doesNotMatch(h.html(), /2025-01-06/);
  await h.settle(); h.requests.at(-1).resolve(result([])); await h.settle();
  assert.doesNotMatch(h.html(), /2025-01-06/);
  assert.ok(walk(h.field("Сохранённые недели")).some(node => node.props.value === "2025-02-03"));
  h.unmount();
});
