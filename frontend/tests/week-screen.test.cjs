const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function load(file, dependencies = {}, globals = {}) {
  const output = ts.transpileModule(readFileSync(path.join(__dirname, "../app", file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(output, { exports, AbortController, URL, URLSearchParams, ...globals,
    require: name => dependencies[name] ?? require(name) });
  return exports;
}
const library = load("recipe-library.ts");
const menu = load("week-menu.ts", { "./recipe-library": library });
const archive = load("week-archive.ts", { "./week-menu": menu });
const account = load("week-account.ts", { "./week-archive": archive });
const planning = load("recipe-week.ts", { "./week-archive": archive });
const filters = load("library-filters.ts");
const screen = load("week-screen.ts", { "./week-account": account, "./recipe-library": library });
const WEEK = "2027-01-04", DAY = "2027-01-06", PATH = "/api/week-plans/" + WEEK;
const entry = (slot = 0, id = 1, rest = {}) => ({ slot, id, batches: 1, done: false, ...rest });
const plan = (version = 1, entries = [entry()], week = WEEK) => ({ week, version, entries });
const page = (items = [{ week: WEEK, version: 1, dishes: 1 }], next_before = null) => ({ items, next_before });
const dish = (id = 1, changes = {}) => ({ id, is_saved: true, mode: "from_products", title: "Блюдо " + id,
  ingredients: [{ name: "рис", quantity: "100 г" }], steps: [{ instruction: "Сварите рис." }],
  missing_products: [], preparation_time_minutes: 20, generator: "demo", warning: "", ...changes });
const plain = value => JSON.parse(JSON.stringify(value));
class ApiError extends Error { constructor(message, status) { super(message); this.status = status; } }

test("Правка одной позиции сохраняет свежие изменения других дней и NULL-ссылки", () => {
  const shown = plan(3, [entry(), entry(2, null)]), fresh = plan(4, [entry(), entry(2, null), entry(20, 7, { done: true })]);
  const before = JSON.stringify(fresh);
  assert.deepEqual(plain(screen.changeWeek(fresh, shown, { kind: "batches", slot: 0, value: 3 })),
    [entry(0, 1, { batches: 3 }), entry(2, null), entry(20, 7, { done: true })]);
  assert.equal(JSON.stringify(fresh), before);
  assert.deepEqual(plain(screen.changeWeek(fresh, shown, { kind: "remove", slot: 2 })), [entry(), entry(20, 7, { done: true })]);
});

test("Изменившуюся запись и невидимые правки перед очисткой нельзя перезаписать", () => {
  const shown = plan(), fresh = plan(2, [entry(0, 2)]);
  for (const command of [{ kind: "done", slot: 0, value: true }, { kind: "batches", slot: 0, value: 2 },
    { kind: "remove", slot: 0 }, { kind: "clear" }]) assert.throws(() => screen.changeWeek(fresh, shown, command), screen.WeekChanged);
  assert.throws(() => screen.changeWeek(plan(2, [entry(), entry(2)]), shown, { kind: "clear" }), screen.WeekChanged);
  assert.throws(() => screen.changeWeek(plan(2, [], "2027-01-11"), shown, { kind: "clear" }), screen.WeekChanged);
  assert.deepEqual(plain(screen.changeWeek(plan(2, []), shown, { kind: "clear" })), []);
});

test("Уже выполненная точная правка не требует повторной записи", () => {
  const shown = plan();
  for (const [command, entries] of [[{ kind: "done", slot: 0, value: true }, [entry(0, 1, { done: true })]],
    [{ kind: "batches", slot: 0, value: 2 }, [entry(0, 1, { batches: 2 })]], [{ kind: "remove", slot: 0 }, []]]) {
    assert.deepEqual(plain(screen.changeWeek(plan(2, entries), shown, command)), entries);
  }
  for (const command of [{ kind: "done", slot: 0, value: 1 }, { kind: "batches", slot: 0, value: 11 },
    { kind: "batches", slot: 0, value: 1.5 }, { kind: "remove", slot: 21 }, { kind: "wrong", slot: 0 }]) {
    assert.throws(() => screen.changeWeek(shown, shown, command));
  }
  const removed = plan(1, [entry(0, null)]);
  assert.throws(() => screen.changeWeek(removed, removed, { kind: "done", slot: 0, value: true }));
});

test("Список обновляет только покрытый диапазон; курсор и ранние недели не теряются", () => {
  const listing = page([{ week: WEEK, version: 1, dishes: 1 }], WEEK);
  const empty = screen.weekListAfter(listing, plan(2, []));
  assert.deepEqual(plain(empty), page([], WEEK));
  assert.equal(screen.weekListAfter(listing, plan(3, [entry()], "2026-12-28")).items.length, 1);
  assert.equal(screen.weekListAfter(listing, plan(3, [entry(), entry(2)])).items[0].dishes, 2);
  assert.equal(screen.appendWeeks(listing, page([{ week: "2026-12-28", version: 1, dishes: 1 }])).items.length, 2);
  assert.throws(() => screen.appendWeeks(listing, listing));
  assert.throws(() => screen.appendWeeks(page(Array.from({ length: 1040 }, (_, i) => ({ week: String(i) }))), page()));
  assert.equal(screen.calendarLabel("2026-12-28", 6), "03.01.2027");
  assert.equal(screen.calendarLabel("9999-12-27", 6), "02.01.10000");
});

test("Рецепты читаются по уникальным ID с ограниченной параллельностью", async () => {
  const waiting = [], calls = [], controller = new AbortController(); let active = 0, maximum = 0;
  const promise = screen.planRecipes((path, signal) => {
    calls.push(path); assert.equal(signal, controller.signal); maximum = Math.max(maximum, ++active);
    return new Promise(resolve => waiting.push(() => { active--; resolve(dish(Number(path.split("/").pop()))); }));
  }, [entry(0, 1), entry(1, 1), entry(2, null), ...[2, 3, 4, 5].map((id, i) => entry(i + 3, id))], controller.signal);
  assert.equal(waiting.length, 3);
  while (waiting.length) { waiting.shift()(); await new Promise(resolve => setImmediate(resolve)); }
  const result = await promise;
  assert.equal(result.size, 5); assert.equal(maximum, 3); assert.equal(new Set(calls).size, 5);
});

test("Недоступный состав, чужой ID и сбой не восстанавливают старое содержимое", async () => {
  const controller = new AbortController();
  const values = [dish(1, { availability: "blocked", title: "PRIVATE_BLOCKED" }), dish(2, { availability: "check_unavailable" }),
    dish(999), { id: 4, title: "bad" }, dish(5, { is_saved: false }), Error("synthetic failure")];
  const result = await screen.planRecipes(async path => {
    const value = values[Number(path.split("/").pop()) - 1]; if (value instanceof Error) throw value; return value;
  }, values.map((_, i) => entry(i, i + 1)), controller.signal);
  for (const id of [1, 2, 3, 4, 6]) assert.equal(result.get(id), null);
  assert.equal(result.get(5).is_saved, false);
  controller.abort(); await assert.rejects(() => screen.planRecipes(async () => dish(), [entry()], controller.signal));
  await assert.rejects(() => screen.planRecipes(async () => dish(), Array.from({ length: 22 }, () => entry()), new AbortController().signal));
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

// Настоящие эффекты и обработчики без браузера, localStorage, модели и почты.
function harness(initial = {}) {
  const slots = [], pending = new Map(), requests = [], dates = [], opened = [], prompts = [], timers = new Map();
  let token = "owner-a", props = { token, date: DAY, disabled: false, onDate: date => dates.push(date),
    onOpen: (...args) => opened.push(args), ...initial };
  let cursor = 0, dirty = true, rendered = false, tree, allowed = true, timer = 0;
  const changed = (a, b) => !a || a.length !== b.length || a.some((v, i) => !Object.is(v, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const i = cursor++; if (!slots[i]) slots[i] = { value: typeof initial === "function" ? initial() : initial };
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
  const Component = load("WeekPlansPage.tsx", { react: hooks, "./library-filters": filters,
    "./week-account": account, "./week-screen": screen, "./recipe-week": planning,
    "./week-archive": archive, "./week-menu": menu,
    "./api": { ApiError, api: (url, init = {}, owner) => new Promise((resolve, reject) => {
      const call = { url, init, token: owner, settled: false,
        resolve: value => { call.settled = true; resolve(value); }, reject: error => { call.settled = true; reject(error); } };
      requests.push(call);
    }) },
  }, { sessionStorage: { getItem: () => token },
    localStorage: new Proxy({}, { get: () => assert.fail("Меню аккаунта не читает localStorage") }),
    setTimeout: (callback, ms) => { assert.equal(ms, 25000); timers.set(++timer, callback); return timer; },
    clearTimeout: id => timers.delete(id), window: { confirm: prompt => { prompts.push(prompt); return allowed; } } }).default;
  function render() { cursor = 0; dirty = false; tree = Component(props); rendered = true; }
  async function settle() {
    for (let turn = 0, idle = 0; turn < 50; turn++) {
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
    assert.fail("Эффекты страницы меню не стабилизировались");
  }
  const button = label => {
    const node = walk(tree).find(n => n.type === "button" && (n.props["aria-label"] === label || text(n) === label));
    assert.ok(node, "Нет кнопки: " + label); return node;
  };
  const control = label => {
    const node = walk(tree).find(n => n.props["aria-label"] === label && ["input", "select"].includes(n.type));
    assert.ok(node, "Нет поля: " + label); return node;
  };
  const h = { requests, dates, opened, prompts, timers, button, control, settle, html: () => renderToStaticMarkup(tree),
    async click(label) { button(label).props.onClick(); await settle(); },
    async change(label, value) { control(label).props.onChange({ currentTarget: { value, checked: value } }); await settle(); },
    call(url, method = "GET") { const call = requests.find(r => !r.settled && r.url === url && (r.init.method || "GET") === method); assert.ok(call, "Нет запроса: " + method + " " + url); return call; },
    async resolve(call, value, fail = false) { call[fail ? "reject" : "resolve"](value); await settle(); },
    async readRecipes(values = {}) {
      for (let turn = 0; turn < 10; turn++) {
        const calls = requests.filter(r => !r.settled && /^\/api\/recipes\/\d+$/.test(r.url));
        if (!calls.length) break;
        for (const call of calls) {
          const id = Number(call.url.split("/").pop()), value = Object.hasOwn(values, id) ? values[id] : dish(id);
          call[value instanceof Error ? "reject" : "resolve"](value);
        }
        await settle();
      }
    },
    confirm(value) { allowed = value; },
    update(changes) { props = { ...props, ...changes }; if (Object.hasOwn(changes, "token")) token = changes.token; render(); },
    session(value) { token = value; },
    async timeout() { for (const callback of [...timers.values()]) callback(); await settle(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
  return h;
}
async function opened(h, snapshot = plan(), listing = page(), recipes = {}) {
  await h.settle();
  await h.resolve(h.call(PATH), snapshot);
  await h.resolve(h.call("/api/week-plans?limit=20"), listing);
  await h.readRecipes(recipes);
}
const DONE = "Приготовлено: 04.01.2027 · Завтрак", COUNT = "Количество: 04.01.2027 · Завтрак";
const REMOVE = "Убрать: 04.01.2027 · Завтрак", REFRESH = "Обновить меню";

test("Страница читает аккаунт и рецепты без записи и localStorage, переход сохраняет дату", async () => {
  const h = harness(); await opened(h);
  assert.match(h.html(), /Меню недели/); assert.match(h.html(), /Блюдо 1/);
  assert.equal(h.requests.filter(r => r.init.method === "PUT").length, 0);
  assert.ok(h.requests.every(r => r.token === "owner-a"));
  await h.click("Блюдо 1 ↗"); assert.equal(h.opened[0][1], "/menu?date=" + DAY);
  await h.click("Следующая →"); assert.equal(h.dates[0], "2027-01-11"); h.unmount();
});

test("Сбой списка недель не мешает открыть конкретную неделю и повторить загрузку", async () => {
  const h = harness(); await h.settle(); await h.resolve(h.call(PATH), plan());
  await h.resolve(h.call("/api/week-plans?limit=20"), Error("synthetic list"), true); await h.readRecipes();
  assert.match(h.html(), /Блюдо 1/); assert.match(h.html(), /Список недель пока недоступен/);
  await h.click(REFRESH); assert.ok(h.call(PATH)); h.unmount();
});

test("Готовность использует свежий план и сохраняет чужую правку другого дня", async () => {
  const h = harness(); await opened(h); await h.change(DONE, true);
  await h.resolve(h.call(PATH), plan(4, [entry(), entry(20, 8, { batches: 2 }), entry(2, null)]));
  const write = h.call(PATH, "PUT"), rows = [entry(0, 1, { done: true }), entry(2, null), entry(20, 8, { batches: 2 })];
  assert.deepEqual(JSON.parse(write.init.body), { expected_version: 4, entries: rows });
  await h.resolve(write, plan(5, rows)); await h.readRecipes();
  assert.equal(h.control(DONE).props.checked, true); assert.match(h.html(), /Изменение сохранено/);
  assert.equal(h.requests.filter(r => r.init.method === "PUT").length, 1); h.unmount();
});

test("Количество сохраняется явно выбранным значением без изменения других полей", async () => {
  const h = harness(); await opened(h); await h.change(COUNT, "3"); await h.resolve(h.call(PATH), plan());
  const write = h.call(PATH, "PUT"), rows = [entry(0, 1, { batches: 3 })];
  assert.deepEqual(JSON.parse(write.init.body), { expected_version: 1, entries: rows });
  await h.resolve(write, plan(2, rows)); await h.readRecipes(); assert.equal(h.control(COUNT).props.value, 3); h.unmount();
});

for (const clear of [false, true]) test("Удаление требует подтверждения, очистка всей недели: " + clear, async () => {
  const h = harness(); await opened(h); h.confirm(false); const action = clear ? "Очистить неделю" : REMOVE;
  await h.click(action); await h.resolve(h.call(PATH), plan());
  assert.equal(h.requests.filter(r => r.init.method === "PUT").length, 0); assert.equal(h.prompts.length, 1);
  h.confirm(true); await h.click(action); await h.resolve(h.call(PATH), plan());
  const write = h.call(PATH, "PUT"); assert.deepEqual(JSON.parse(write.init.body), { expected_version: 1, entries: [] });
  await h.resolve(write, plan(2, [])); assert.match(h.html(), /пока ничего не запланировано/); h.unmount();
});

test("Чужое изменение той же записи блокирует PUT до явного обновления", async () => {
  const h = harness(); await opened(h); await h.change(DONE, true);
  await h.resolve(h.call(PATH), plan(2, [entry(0, 9)]));
  assert.match(h.html(), /изменилась на другом устройстве/); assert.equal(h.control(DONE).props.disabled, true);
  assert.equal(h.requests.filter(r => r.init.method === "PUT").length, 0);
  await h.click(REFRESH); await opened(h, plan(2, [entry(0, 9)]));
  assert.match(h.html(), /Блюдо 9/); assert.equal(h.control(DONE).props.disabled, false); h.unmount();
});

test("Двойное событие даёт одно чтение и одну запись", async () => {
  const h = harness(); await opened(h); const action = h.control(DONE).props.onChange;
  action({ currentTarget: { checked: true } }); action({ currentTarget: { checked: true } }); await h.settle();
  assert.equal(h.requests.filter(r => r.url === PATH).length, 2);
  await h.resolve(h.call(PATH), plan());
  assert.equal(h.requests.filter(r => r.init.method === "PUT").length, 1); h.unmount();
});

for (const error of [Error("synthetic lost reply"), new ApiError("synthetic conflict", 409)]) {
  test("Неизвестный ответ или конфликт не повторяет запись: " + error.message, async () => {
    const h = harness(); await opened(h); await h.change(DONE, true); await h.resolve(h.call(PATH), plan());
    await h.resolve(h.call(PATH, "PUT"), error, true);
    assert.equal(h.control(DONE).props.disabled, true);
    assert.equal(h.requests.filter(r => r.init.method === "PUT").length, 1);
    await h.click(REFRESH); await opened(h, plan(2, [entry(0, 1, { done: true })]));
    assert.equal(h.control(DONE).props.checked, true); assert.equal(h.control(DONE).props.disabled, false);
    assert.equal(h.requests.filter(r => r.init.method === "PUT").length, 1); h.unmount();
  });
}

test("Тайм-аут записи не принимает запоздалый успешный ответ без проверки", async () => {
  const h = harness(); await opened(h); await h.change(DONE, true); await h.resolve(h.call(PATH), plan());
  const write = h.call(PATH, "PUT"); await h.timeout(); assert.equal(write.init.signal.aborted, true);
  await h.resolve(write, plan(2, [entry(0, 1, { done: true })]));
  assert.equal(h.control(DONE).props.checked, false); assert.equal(h.control(DONE).props.disabled, true);
  assert.match(h.html(), /Сохранение не подтверждено/); h.unmount();
});

test("Уже выполненная правка перечитывает данные без лишнего PUT", async () => {
  const h = harness(); await opened(h); await h.change(DONE, true);
  await h.resolve(h.call(PATH), plan(2, [entry(0, 1, { done: true })])); await h.readRecipes();
  assert.equal(h.requests.filter(r => r.init.method === "PUT").length, 0);
  assert.equal(h.control(DONE).props.checked, true); assert.match(h.html(), /Эта правка уже есть/); h.unmount();
});

test("Известный отказ валидации сохраняет поля и не блокирует исправление", async () => {
  const h = harness(); await opened(h); await h.change(COUNT, "3"); await h.resolve(h.call(PATH), plan());
  await h.resolve(h.call(PATH, "PUT"), new ApiError("Сначала сохраните рецепт в книгу.", 422), true);
  assert.equal(h.control(COUNT).props.value, 1); assert.equal(h.control(COUNT).props.disabled, false);
  assert.match(h.html(), /Сначала сохраните рецепт в книгу/); h.unmount();
});

test("Сбой рецептов после подтверждённого PUT не превращает запись в неизвестную", async () => {
  const h = harness(); await opened(h); await h.change(DONE, true); await h.resolve(h.call(PATH), plan());
  await h.resolve(h.call(PATH, "PUT"), plan(2, [entry(0, 1, { done: true })]));
  await h.timeout(); await h.resolve(h.call("/api/recipes/1"), Error("late read"), true);
  assert.match(h.html(), /Изменение сохранено/); assert.doesNotMatch(h.html(), /Перед новой правкой перечитайте/);
  assert.equal(h.button(REMOVE).props.disabled, false); h.unmount();
});

test("Удалённые и недоступные блюда не показывают прежний состав и доступны для удаления", async () => {
  const h = harness(); await opened(h, plan(1, [entry(0, null), entry(1, 2), entry(2, 3)]), page(),
    { 2: dish(2, { availability: "blocked", title: "PRIVATE_BLOCKED" }), 3: dish(3, { is_saved: false }) });
  assert.match(h.html(), /Рецепт удалён/); assert.match(h.html(), /Рецепт недоступен/);
  assert.doesNotMatch(h.html(), /PRIVATE_BLOCKED/);
  assert.equal(h.control(DONE).props.disabled, true); assert.equal(h.button(REMOVE).props.disabled, false);
  assert.equal(h.control("Количество: 04.01.2027 · Ужин").props.disabled, true);
  assert.match(h.html(), /убран из избранного/); h.unmount();
});

test("Пагинация не теряет уже открытые недели при сбое и не пишет план", async () => {
  const listing = page([{ week: WEEK, version: 1, dishes: 1 }], WEEK), h = harness(); await opened(h, plan(), listing);
  await h.click("Более ранние недели"); const url = "/api/week-plans?limit=20&before=" + WEEK;
  await h.resolve(h.call(url), Error("synthetic list loss"), true);
  assert.match(h.html(), /Уже открытый список сохранён/);
  await h.click("Более ранние недели"); await h.resolve(h.call(url), page([{ week: "2026-12-28", version: 1, dishes: 2 }]));
  assert.match(h.html(), /28.12.2026/); assert.equal(h.requests.filter(r => r.init.method === "PUT").length, 0); h.unmount();
});

test("Очистка последней открытой недели не объявляет пустым весь архив с продолжением", async () => {
  const h = harness(); await opened(h, plan(), page([{ week: WEEK, version: 1, dishes: 1 }], WEEK));
  await h.click("Очистить неделю"); await h.resolve(h.call(PATH), plan());
  await h.resolve(h.call(PATH, "PUT"), plan(2, []));
  assert.match(h.html(), /Можно загрузить более ранние/);
  assert.equal(h.button("Более ранние недели").props.disabled, false);
  assert.doesNotMatch(h.html(), /Сохранённых планов пока нет/); h.unmount();
});

for (const change of [{ token: "owner-b" }, { date: "2027-01-13" }, { disabled: true }]) {
  test("Новый контекст скрывает старый план и отсекает позднюю запись: " + JSON.stringify(change), async () => {
    const h = harness(); await opened(h); await h.change(DONE, true); await h.resolve(h.call(PATH), plan());
    const write = h.call(PATH, "PUT"); h.update(change);
    assert.doesNotMatch(h.html(), /Блюдо 1/); await h.settle(); assert.equal(write.init.signal.aborted, true);
    await h.resolve(write, plan(2, [entry(0, 1, { done: true })]));
    assert.doesNotMatch(h.html(), /Изменение сохранено/); h.unmount();
  });
}

test("Переход на неверную дату отменяет ожидание и позволяет выбрать текущую неделю", async () => {
  const h = harness(); await h.settle(); const old = h.call(PATH);
  h.update({ date: "2027-02-29" }); await h.settle();
  assert.equal(old.init.signal.aborted, true); assert.equal(h.button("Текущая неделя").props.disabled, false);
  assert.match(h.html(), /В адресе указана неверная дата/); await h.click("Текущая неделя"); assert.equal(h.dates.length, 1); h.unmount();
});

test("Уход и внешняя смена сессии отсекают поздние ответы без повторной записи", async () => {
  for (const mode of ["unmount", "session"]) {
    const h = harness(); await h.settle(); const pending = h.call(PATH);
    if (mode === "unmount") h.unmount(); else h.session("owner-b");
    await h.resolve(pending, plan()); await h.resolve(h.call("/api/week-plans?limit=20"), page());
    assert.equal(h.requests.length, 2); if (mode !== "unmount") h.unmount();
  }
});

test("Гостю не отправляются запросы; неверная дата не выбирает произвольную неделю", async () => {
  for (const props of [{ token: "" }, { date: "2027-02-29" }]) {
    const h = harness(props); await h.settle(); assert.equal(h.requests.length, 0); h.unmount();
  }
});

test("Сменившаяся до эффекта сессия не отправляет запрос от старого аккаунта", async () => {
  const h = harness(); h.session("owner-b"); await h.settle();
  assert.equal(h.requests.length, 0); h.unmount();
});

test("Названия отображаются текстом, а SSR не содержит данных и не делает HTTP", async () => {
  const h = harness(); await opened(h, plan(), page(), { 1: dish(1, { title: "<img src=x onerror=alert(1)>" }) });
  assert.match(h.html(), /&lt;img/); assert.doesNotMatch(h.html(), /<img/); h.unmount();
  const Component = load("WeekPlansPage.tsx", { react: React, "./library-filters": filters, "./week-account": account,
    "./week-screen": screen, "./recipe-week": planning, "./week-archive": archive, "./week-menu": menu,
    "./api": { ApiError, api: () => assert.fail("SSR не читает аккаунт") } }).default;
  const html = renderToStaticMarkup(React.createElement(Component, { token: "synthetic-private-token", date: DAY, disabled: false, onOpen() {}, onDate() {} }));
  assert.doesNotMatch(html, /synthetic-private-token|Блюдо 1/); assert.match(html, /Меню недели/);
});
