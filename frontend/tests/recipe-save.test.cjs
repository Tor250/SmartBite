const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const CACHE = "smartbite-current";
const OWNER = { token: "synthetic-token-a", email: "reader-a@example.test" };
const OTHER = { token: "synthetic-token-b", email: "reader-b@example.test" };
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
let uuid = 0;
const nextKey = () => "00000000-0000-4000-8000-" + String(++uuid).padStart(12, "0");
const source = {
  mode: "from_products", products: ["рис"], description: "На двоих", preferences: ["неострое"],
  exclusions: ["молоко"], difficulty: null, difficulty_min: 1, difficulty_max: 4,
  equipment: ["кастрюля"], request_context: "Соус отдельно", ai_review_enabled: true, provider: "gemini",
};
const recipe = {
  id: null, mode: "from_products", title: "Рис с томатом", ingredients: [{ name: "рис", quantity: "100 г" }],
  steps: [{ instruction: "Приготовьте рис.", duration_minutes: 20 }], preparation_time_minutes: 20,
  missing_products: [], estimated_difficulty: 2, warning: "Проверка состава ограничена.", generator: "ai",
  input_products: ["рис"], is_saved: false,
};
const apiModule = load("api.ts", {}, { process: { env: { NEXT_PUBLIC_API_URL: "" } } });
const { ApiError, generationErrorMessage } = apiModule;
const Empty = () => null;
const Account = () => null;
const Difficulty = () => null;
const PersonalDifficulty = () => null;
const Profile = () => null;
const Feedback = () => null;
const Nutrition = () => null;
const PROFILE = { email: OWNER.email, preferences: [], exclusions: [], allergies: [], provider: "default",
  ai_review_enabled: false, save_history: false };
function load(filename, dependencies = {}, globals = {}) {
  const output = ts.transpileModule(readFileSync(path.join(__dirname, "../app", filename), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(output, { exports, Error, AbortController, URL, URLSearchParams, ...globals,
    require(name) {
      if (Object.hasOwn(dependencies, name)) return dependencies[name];
      if (name === "react/jsx-runtime") return require(name);
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  return exports;
}
const library = load("recipe-library.ts");
const recovery = load("session-recovery.ts", { "./recipe-library": library, "./library-filters": load("library-filters.ts") });
function walk(value) {
  if (Array.isArray(value)) return value.flatMap(walk);
  return React.isValidElement(value) ? [value, ...walk(value.props.children)] : [];
}
function text(value) {
  if (value == null || typeof value === "boolean") return "";
  if (Array.isArray(value)) return value.map(text).join("");
  return React.isValidElement(value) ? text(value.props.children) : String(value);
}
function makeStorage(map, fail) {
  return {
    getItem(key) { if (key === CACHE && fail.read) throw new Error("synthetic read"); return map.get(key) ?? null; },
    setItem(key, value) {
      if (key === CACHE && fail.write) throw new Error("synthetic write");
      map.set(key, key === CACHE && fail.corrupt ? "{}" : String(value));
    },
    removeItem(key) { map.delete(key); },
  };
}

// Выполняются настоящие hooks и обработчики Workspace; браузера, сети и настоящих аккаунтов нет.
function harness(options = {}) {
  const storage = options.storage || new Map();
  const owner = options.owner === null ? null : options.owner || OWNER;
  if (!options.storage) {
    if (owner) { storage.set("smartbite-token", owner.token); storage.set("smartbite-email", owner.email); }
    if (options.recipe !== null) storage.set(CACHE, JSON.stringify({ recipe: options.recipe || recipe, source, owner: owner?.email || "anonymous" }));
  }
  const slots = [], pending = new Map(), calls = [], navigations = [], scrolls = [], elementScrolls = [], focuses = [], fail = {};
  let pathname = "/recipes/current", query = "", cursor = 0, tree, dirty = false, writes = 0, timer = 0;
  const sessionListeners = new Set();
  let confirm = true;
  const changed = (a, b) => !a || a.length !== b.length || a.some((value, i) => !Object.is(value, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const index = cursor++;
      const slot = slots[index] || (slots[index] = { value: typeof initial === "function" ? initial() : initial });
      return [slot.value, (update) => {
        const value = typeof update === "function" ? update(slot.value) : update;
        if (!Object.is(value, slot.value)) { slot.value = value; dirty = true; writes++; }
      }];
    },
    useRef(initial) {
      const index = cursor++;
      return (slots[index] || (slots[index] = { ref: { current: initial } })).ref;
    },
    useMemo(fn) { cursor++; return fn(); },
    useEffect(effect, deps) {
      const index = cursor++, slot = slots[index] || (slots[index] = {});
      if (changed(slot.deps, deps)) { slot.deps = deps; pending.set(index, effect); }
    },
  };
  const local = new Map([[ "smartbite-profile-setup:" + OWNER.email, "done" ],
    [ "smartbite-profile-setup:" + OTHER.email, "done" ]]);
  const window = {
    sessionStorage: makeStorage(storage, fail), localStorage: makeStorage(local, {}),
    setTimeout() { return ++timer; }, clearTimeout() {},
    scrollTo(value) { scrolls.push({ top: value.top, behavior: value.behavior }); }, confirm: () => confirm,
    location: { origin: "https://synthetic.example.test" },
  };
  const dependencies = {
    "./SkipLink": load("SkipLink.tsx"),
    react: hooks, "./DifficultyRange": { default: Difficulty }, "./recipe-library": library, "./design-presets": { DEFAULT_DESIGN: "synthetic" },
    "./library-filters": load("library-filters.ts"), "./recipe-context": load("recipe-context.ts"),
    "./product-input": { PRODUCT_INPUT_HINT: "Укажите продукты через запятую." }, "./ProfilePage": { default: Profile, EMPTY_PROFILE: PROFILE },
    "./AccountDialog": { default: ({ children }) => children },
    "./AccountAccess": { default: Account }, "next/link": { default: ({ children, onNavigate, ...props }) => React.createElement("a", props, children) },
    "next/navigation": { useRouter: () => ({ push: (href) => navigations.push(href) }),
      usePathname: () => pathname, useSearchParams: () => new URLSearchParams(query) },
    "./session-recovery": recovery,
    "./api": { ApiError,
      generationErrorMessage,
      watchSessionRejections(listener) { sessionListeners.add(listener); return () => sessionListeners.delete(listener); },
      api(url, init = {}, token) {
      const call = { url, init, token };
      calls.push(call);
      let result;
      if (url === "/api/generation/options") result = Promise.resolve(options.providers || []);
      else if (url === "/api/generation/capabilities") result = Promise.resolve({ health_context_available: false });
      else if (url === "/api/profile") result = typeof options.readProfile === "function" ? options.readProfile(call)
        : Promise.resolve({ ...PROFILE, email: storage.get("smartbite-email") });
      else if (url.startsWith("/api/recipes/page")) result = typeof options.readHistory === "function"
        ? options.readHistory(call) : Promise.resolve({ items: options.history || [] });
      else if (url === "/api/admin/operations?period=today") result = Promise.reject(new ApiError("Доступ закрыт", 403));
      else if (url === "/api/auth/logout") result = Promise.resolve();
      else if (url === "/api/recipes/recheck" && !options.deferRecovery) result = Promise.resolve({ valid: true });
      else result = new Promise((resolve, reject) => Object.assign(call, { resolve, reject }));
      return result.catch(error => {
        if (token && !init.signal?.aborted && !url.startsWith("/api/auth/")
          && (error.status === 401 || error.status === 403 && error.code === "EMAIL_NOT_VERIFIED")) {
          for (const listener of sessionListeners) listener({ token, reason: error.status === 401 ? "expired" : "verification" });
        }
        throw error;
      });
    } },
  };
  for (const name of ["FeedbackDialog", "RecipeLibrary", "BookSuggestions", "CookingOptions", "NutritionPanel", "RecipeFeedback", "RecipeDifficulty",
    "OperationsReport", "RecipePresented", "HelpPage", "RequestRestrictions", "FeedbackReports"]) dependencies["./" + name] = { default: Empty };
  dependencies["./RecipeDifficulty"] = { default: PersonalDifficulty };
  dependencies["./FeedbackDialog"] = { default: Feedback };
  dependencies["./NutritionPanel"] = { default: Nutrition };
  const Workspace = load("Workspace.tsx", dependencies, {
    window, crypto: { randomUUID: nextKey }, navigator: { clipboard: { writeText: async () => {} } },
    document: { body: { dataset: {} }, getElementById: (id) => ({
      focus(value) { focuses.push({ id, preventScroll: value?.preventScroll }); },
      scrollIntoView(value) { elementScrolls.push({ id, behavior: value.behavior, block: value.block }); },
    }) },
  }).default;
  function render() { dirty = false; cursor = 0; tree = Workspace({ children: null }); return tree; }
  async function settle() {
    let idle = 0;
    for (let turn = 0; turn < 50; turn++) {
      let work = false;
      if (dirty || !tree) { render(); work = true; }
      if (pending.size) {
        const effects = [...pending.entries()]; pending.clear(); work = true;
        for (const [index, effect] of effects) { slots[index].cleanup?.(); slots[index].cleanup = effect(); }
      }
      await new Promise(resolve => setImmediate(resolve));
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 4) return;
    }
    assert.fail("Цикл render/effect не завершился");
  }
  const h = {
    storage, calls, navigations, scrolls, elementScrolls, focuses, fail, render, settle,
    get writes() { return writes; },
    html: () => renderToStaticMarkup(tree),
    button(label) {
      const node = walk(tree).find((node) => node.type === "button" && text(node) === label);
      assert.ok(node, "Нет кнопки: " + label); return node;
    },
    async click(label) { const button = h.button(label); assert.ok(!button.props.disabled); void button.props.onClick(); await settle(); },
    async resolve(call, value) { call.resolve(value); await settle(); },
    async reject(call, error) { call.reject(error); await settle(); },
    async navigate(url) { const parsed = new URL(url, window.location.origin); pathname = parsed.pathname; query = parsed.search.slice(1); render(); await settle(); },
    async logout() { await h.navigate("/profile"); const node = walk(tree).find((node) => node.type === Profile); assert.ok(node); await node.props.onLogout(); await settle(); },
    account() { return walk(tree).find((node) => node.type === Account); },
    feedback() { return walk(tree).find((node) => node.type === Feedback); },
    nutrition() { return walk(tree).find((node) => node.type === Nutrition); },
    panel(section) { return walk(tree).find((node) => node.props.id === "recipe-panel-" + section); },
    refinement() { return walk(tree).find((node) => node.type === "textarea" && node.props.id === "refinement-comment"); },
    refinementModes() {
      const group = walk(tree).find((node) => node.type === "div" && node.props.role === "group"
        && node.props["aria-label"] === "Способ доработки рецепта");
      assert.ok(group, "Режимы доработки должны быть именованной группой");
      return walk(group).filter((node) => node.type === "button");
    },
    editProducts(value) { const field = walk(tree).find((node) => node.type === "textarea" && node.props.required); assert.ok(field); field.props.onChange({ target: { value } }); },
    async refineAgain() {
      const field = walk(tree).find((node) => node.type === "textarea" && node.props.id === "refinement-comment"); assert.ok(field);
      field.props.onChange({ target: { value: "Поясните шаг" } }); await settle();
      await h.click("Отправить пожелание →");
      const call = calls.findLast((call) => call.url === "/api/recipes/refine-transient"); assert.ok(call);
      await h.resolve(call, { ...recipe });
    },
    async login(identity, restore = true) {
      await h.click("Войти");
      const node = walk(tree).find((node) => node.type === Account); assert.ok(node);
      await node.props.onAuthenticated({ access_token: identity.token, email: identity.email }); await settle();
      // Прежние сценарии продолжают ту же пользовательскую операцию после явного восстановления.
      if (restore && walk(tree).some(node => node.type === "button" && text(node) === "Восстановить данные")) {
        await h.click("Восстановить данные");
      }
    },
    confirm(value) { confirm = value; },
    rejectSession(token, reason = "expired") { for (const listener of sessionListeners) listener({ token, reason }); },
    range() { const node = walk(tree).find((node) => node.type === Difficulty); assert.ok(node); return node; },
    personalDifficulty() { const node = walk(tree).find((node) => node.type === PersonalDifficulty); assert.ok(node); return node; },
    form() { const node = walk(tree).find((node) => node.type === "form"); assert.ok(node); return node; },
    submitBusy() { return walk(h.form()).find((node) => node.type === "button" && node.props.type === "submit").props.disabled; },
    wishes() {
      const label = walk(tree).find((node) => node.type === "label" && text(node).includes("Пожелания к рецепту"));
      assert.ok(label, "Нет поля пожеланий");
      const field = walk(label).find((node) => node.type === "textarea");
      assert.ok(field); return field;
    },
    async mood() {
      const group = walk(tree).find((node) => node.type === "div" && node.props.role === "group"
        && node.props["aria-label"] === "Способ подбора рецепта");
      assert.ok(group);
      const button = walk(group).find((node) => node.type === "button" && text(node).includes("По настроению"));
      assert.ok(button); assert.equal(button.props.type, "button");
      assert.equal(typeof button.props["aria-pressed"], "boolean");
      button.props.onClick(); await settle();
      const selected = walk(tree).find((node) => node.type === "button" && text(node).includes("По настроению"));
      assert.ok(selected); assert.equal(selected.props["aria-pressed"], true);
    },
    async generateAgain() {
      await h.navigate("/");
      const form = walk(tree).find((node) => node.type === "form"); assert.ok(form);
      void form.props.onSubmit({ preventDefault() {} }); await settle();
      const call = calls.findLast((call) => call.url === "/api/recipes/generate"); assert.ok(call);
      await h.resolve(call, { ...recipe }); await h.navigate("/recipes/current");
    },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
  render(); return h;
}
async function ready(options) { const h = harness(options); await h.settle(); return h; }
const imports = (h) => h.calls.filter((call) => call.url === "/api/recipes/import");
const saves = (h) => h.calls.filter((call) => call.url.endsWith("/save") && call.init.method === "PUT");
const key = (call) => call.init.headers["Idempotency-Key"];
const saved = (id = 41, is_saved = true) => ({ ...recipe, id, is_saved });

const recoveryChecks = h => h.calls.filter(call => call.url === "/api/recipes/recheck");
const feedbackEditor = h => walk(h.render()).find(node => node.props.values && typeof node.props.onSave === "function");

test("Истёкшая сессия сохраняет ввод для того же владельца, без повторного запроса", async () => {
  const h = await ready({ recipe: null }); await h.navigate("/");
  h.editProducts("картофель, лук"); h.wishes().props.onChange({ target: { value: "Без жарки и без острого" } }); await h.settle();
  h.rejectSession(OWNER.token); await h.settle(); assert.ok(h.account());
  assert.equal(h.storage.has("smartbite-token"), false);
  await h.login({ ...OWNER, token: "synthetic-recovery-new" }, false);
  assert.equal(h.calls.filter(call => call.url.includes("/generate")).length, 0);
  await h.click("Восстановить данные");
  assert.equal(walk(h.render()).find(node => node.type === "textarea" && node.props.required).props.value, "картофель, лук");
  assert.equal(h.wishes().props.value, "Без жарки и без острого");
  assert.equal(recoveryChecks(h).length, 0); assert.equal(imports(h).length, 0); h.unmount();
});

test("Уточнение временного рецепта переживает повторный вход после read-only проверки", async () => {
  const h = await ready(); await h.click("Доработка");
  h.refinement().props.onChange({ target: { value: "Объясни, когда добавлять соус" } }); await h.settle();
  await h.click("Отправить пожелание →");
  const first = h.calls.findLast(call => call.url === "/api/recipes/refine-transient");
  await h.reject(first, new ApiError("expired", 401));
  await h.login({ ...OWNER, token: "synthetic-recovery-new" }, false);
  assert.equal(recoveryChecks(h).length, 0);
  await h.click("Восстановить данные");
  assert.equal(recoveryChecks(h).length, 1);
  assert.deepEqual(JSON.parse(recoveryChecks(h)[0].init.body), JSON.parse(library.recipeImportBody(recipe, source)));
  assert.equal(h.refinement().props.value, "Объясни, когда добавлять соус");
  assert.equal(h.panel("refine").props.hidden, false);
  assert.equal(h.calls.filter(call => call.url === "/api/recipes/refine-transient").length, 1);
  assert.equal(imports(h).length, 0); h.unmount();
});

test("Вход другого владельца не переносит контекст и незавершённый импорт", async () => {
  const h = await ready(); await h.click("Сохранить в книгу");
  await h.reject(imports(h)[0], new ApiError("expired", 401));
  await h.login(OTHER, false);
  assert.equal(h.storage.get("smartbite-token"), OTHER.token);
  assert.doesNotMatch(h.html(), /Восстановить данные|Рис с томатом/);
  assert.equal(h.storage.has(CACHE), false); assert.equal(recoveryChecks(h).length, 0); h.unmount();
});

test("Старый отказ после нового входа и повторные отказы не открывают второй контекст", async () => {
  const h = await ready(); h.rejectSession(OWNER.token); h.rejectSession(OWNER.token); await h.settle();
  await h.login(OTHER, false); const before = h.writes;
  h.rejectSession(OWNER.token); await h.settle();
  assert.equal(h.storage.get("smartbite-token"), OTHER.token); assert.equal(h.writes, before);
  assert.equal(h.account(), undefined); h.unmount();
});

test("Недоступный рецепт не восстанавливается из кеша; ввод остаётся для нового подбора", async () => {
  const h = await ready({ deferRecovery: true }); h.rejectSession(OWNER.token); await h.settle();
  await h.login({ ...OWNER, token: "synthetic-recovery-new" }, false);
  await h.click("Восстановить данные"); await h.reject(recoveryChecks(h)[0], new ApiError("blocked", 422));
  await h.navigate(h.navigations.at(-1));
  assert.equal(h.navigations.at(-1), "/"); assert.doesNotMatch(h.html(), /Рис с томатом/);
  assert.match(h.html(), /Прежний рецепт удалён или не проходит текущие проверки/);
  assert.equal(walk(h.render()).find(node => node.type === "textarea" && node.props.required).props.value, "рис");
  assert.equal(h.calls.filter(call => call.url.includes("/generate")).length, 0); h.unmount();
});

for (const outcome of ["network", "shape"]) test("Проверку можно повторить вручную, без скрытого сохранения: " + outcome, async () => {
  const h = await ready({ deferRecovery: true }); h.rejectSession(OWNER.token); await h.settle();
  await h.login({ ...OWNER, token: "synthetic-recovery-new" }, false); await h.click("Восстановить данные");
  if (outcome === "network") await h.reject(recoveryChecks(h)[0], new ApiError("offline", 0));
  else await h.resolve(recoveryChecks(h)[0], { valid: 1 });
  assert.match(h.html(), /Контекст сохранён в памяти/); assert.equal(recoveryChecks(h).length, 1);
  assert.equal(h.button("Восстановить данные").props.disabled, false);
  await h.click("Восстановить данные"); assert.equal(recoveryChecks(h).length, 2);
  assert.equal(imports(h).length, 0); h.unmount();
});

test("Двойное нажатие восстанавливает одним чтением; новая правка отменяет старый ответ", async () => {
  const h = await ready({ deferRecovery: true }); h.rejectSession(OWNER.token); await h.settle();
  await h.login({ ...OWNER, token: "synthetic-recovery-new" }, false); await h.navigate("/");
  const action = h.button("Восстановить данные").props.onClick; action(); action(); await h.settle();
  assert.equal(recoveryChecks(h).length, 1);
  h.editProducts("Новый картофель"); await h.settle(); assert.equal(recoveryChecks(h)[0].init.signal.aborted, true);
  await h.resolve(recoveryChecks(h)[0], { valid: true });
  assert.equal(walk(h.render()).find(node => node.type === "textarea" && node.props.required).props.value, "Новый картофель");
  assert.doesNotMatch(h.html(), /Рис с томатом/); h.unmount();
});

test("Подтверждение замены нового ввода можно отменить без потери контекста", async () => {
  const h = await ready(); h.rejectSession(OWNER.token); await h.settle();
  await h.login({ ...OWNER, token: "synthetic-recovery-new" }, false); await h.navigate("/");
  h.editProducts("Новый картофель"); await h.settle(); h.confirm(false);
  await h.click("Восстановить данные");
  assert.equal(walk(h.render()).find(node => node.type === "textarea" && node.props.required).props.value, "Новый картофель");
  assert.equal(h.button("Восстановить данные").props.disabled, false); h.unmount();
});

test("Смена владельца во время проверки отсекает запоздалый результат", async () => {
  const h = await ready({ deferRecovery: true }); h.rejectSession(OWNER.token); await h.settle();
  await h.login({ ...OWNER, token: "synthetic-recovery-new" }, false); await h.click("Восстановить данные");
  const check = recoveryChecks(h)[0]; await h.logout(); await h.login(OTHER, false);
  const before = h.storage.get(CACHE); await h.resolve(check, { valid: true });
  assert.equal(h.storage.get("smartbite-token"), OTHER.token); assert.equal(h.storage.get(CACHE), before);
  assert.doesNotMatch(h.html(), /Рис с томатом|Прежний контекст восстановлен/); h.unmount();
});

for (const kind of ["rating", "share", "unsave", "delete"]) test("Поздняя запись старого владельца не изменяет новый экран: " + kind, async () => {
  const h = await ready({ recipe: saved(41) });
  if (kind === "rating") { void feedbackEditor(h).props.onSave(); await h.settle(); }
  else await h.click(kind === "share" ? "↗ Поделиться" : kind === "unsave" ? "Убрать из избранного" : "Удалить рецепт");
  const url = "/api/recipes/41" + (kind === "rating" ? "/rating" : kind === "share" ? "/share" : kind === "unsave" ? "/save" : "");
  const call = h.calls.findLast(call => call.url === url);
  await h.logout(); await h.login(OTHER, false);
  const before = { cache: h.storage.get(CACHE), nav: h.navigations.length };
  await h.resolve(call, kind === "share" ? { share_url: "https://synthetic.example.test/shared/old" } : kind === "delete" ? undefined : saved(41));
  assert.equal(h.storage.get("smartbite-token"), OTHER.token); assert.equal(h.storage.get(CACHE), before.cache);
  assert.equal(h.navigations.length, before.nav); assert.doesNotMatch(h.html(), /Оценка сохранена|Ссылка скопирована|Рецепт удалён из истории/); h.unmount();
});

test("Восстановление существующего рецепта читает его заново и возвращает фильтры", async () => {
  const h = await ready({ recipe: saved(41) }); await h.navigate("/recipes/41?return_to=" + encodeURIComponent("/favorites?q=рис&page=2"));
  await h.resolve(h.calls.findLast(call => call.url === "/api/recipes/41"), saved(41));
  h.rejectSession(OWNER.token); await h.settle(); await h.login({ ...OWNER, token: "synthetic-recovery-new" }, false);
  await h.resolve(h.calls.findLast(call => call.url === "/api/recipes/41"), saved(41));
  await h.navigate("/"); await h.click("Восстановить данные");
  const read = h.calls.findLast(call => call.url === "/api/recipes/41");
  await h.resolve(read, { ...saved(41), title: "Проверенное блюдо" });
  assert.match(h.navigations.at(-1), /return_to=/); assert.equal(recoveryChecks(h).length, 0);
  const count = h.calls.filter(call => call.url === "/api/recipes/41").length;
  await h.navigate(h.navigations.at(-1));
  assert.equal(h.calls.filter(call => call.url === "/api/recipes/41").length, count);
  assert.match(h.html(), /Проверенное блюдо/); h.unmount();
});

test("Отказ от восстановления и unmount отключают подписку", async () => {
  const h = await ready(); h.rejectSession(OWNER.token); await h.settle(); await h.click("Не восстанавливать");
  await h.login({ ...OWNER, token: "synthetic-recovery-new" }, false);
  assert.doesNotMatch(h.html(), /Восстановить данные/);
  h.unmount(); const before = h.writes; h.rejectSession("synthetic-recovery-new"); await h.settle(); assert.equal(h.writes, before);
});

test("Черновик профиля возвращается только в редактор, без записи и передачи в проверку рецепта", async () => {
  const h = await ready(); await h.navigate("/profile");
  const profile = () => walk(h.render()).find(node => node.type === Profile).props;
  const draft = { draft: { ...PROFILE, conditions: ["PRIVATE_CONDITION"], medications: ["PRIVATE_MEDICATION"] },
    texts: { preferences: "PRIVATE_DRAFT_TASTE", food_restrictions: "арахис", conditions: "PRIVATE_CONDITION", medications: "PRIVATE_MEDICATION" } };
  profile().onDraftChange(draft); h.rejectSession(OWNER.token); await h.settle();
  await h.login({ ...OWNER, token: "synthetic-recovery-new" }, false); await h.click("Восстановить данные");
  assert.deepEqual(JSON.parse(JSON.stringify(profile().recoveredDraft)), draft);
  assert.deepEqual(profile().profile.preferences, []);
  assert.equal(h.calls.filter(call => call.url === "/api/profile" && call.init.method === "PUT").length, 0);
  assert.ok(recoveryChecks(h).length === 1);
  assert.doesNotMatch(recoveryChecks(h)[0].init.body, /PRIVATE_CONDITION|PRIVATE_MEDICATION|PRIVATE_DRAFT_TASTE/); h.unmount();
});

test("Новый владелец не получает черновик медицинских полей прежнего профиля", async () => {
  const h = await ready({ recipe: null }); await h.navigate("/profile");
  walk(h.render()).find(node => node.type === Profile).props.onDraftChange({ draft: { ...PROFILE, medications: ["PRIVATE_OLD_MEDICATION"] }, texts: { medications: "PRIVATE_OLD_MEDICATION" } });
  h.rejectSession(OWNER.token); await h.settle(); await h.login(OTHER, false);
  assert.equal(walk(h.render()).find(node => node.type === Profile).props.recoveredDraft, null);
  assert.equal(recoveryChecks(h).length, 0); h.unmount();
});

test("Рецепт открывает приготовление; отзыв и доработка доступны, КБЖУ не рендерится", async () => {
  const h = await ready();
  assert.equal(h.panel("cooking").props.hidden, false);
  assert.equal(h.button("Приготовление").props["aria-pressed"], true);
  assert.equal(h.panel("nutrition"), undefined);
  assert.doesNotMatch(h.html(), />КБЖУ</);
  assert.equal(h.nutrition(), undefined);
  await h.click("Отзыв");
  assert.equal(h.panel("review").props.hidden, false);
  assert.equal(h.panel("cooking").props.hidden, true);
  await h.click("Сохранить в книгу");
  await h.resolve(imports(h)[0], saved());
  assert.equal(h.panel("review").props.hidden, false);
  await h.click("Доработка");
  assert.equal(h.panel("refine").props.hidden, false);
  await h.generateAgain();
  assert.equal(h.panel("cooking").props.hidden, false);
  assert.equal(h.nutrition(), undefined);
  h.unmount();
});

test("Пример заполняет только пустое поле нужного режима и не отправляет форму", async () => {
  const h = await ready({ storage: new Map() });
  await h.navigate("/");
  const products = "Картофель, яйца, зелень";
  const example = h.button(products);
  assert.equal(example.props.type, "button");
  const before = h.calls.length;
  await h.click(products);
  assert.equal(h.focuses.at(-1).id, "request-products");
  await h.mood();
  await h.click("Ужин на двоих");
  assert.equal(h.wishes().props.value, "Ужин на двоих");
  assert.equal(h.focuses.at(-1).id, "recipe-wishes");
  await h.click("Из того, что есть");
  assert.match(h.html(), /Картофель, яйца, зелень<\/textarea>/);
  assert.equal(h.calls.length, before);
  h.unmount();
});

test("Настройки раскрываются рядом, сохраняют черновик и отправляют пожелания один раз", async () => {
  const h = await ready();
  await h.navigate("/");
  const find = (id) => walk(h.render()).find((node) => node.props.id === id);
  const optionPanel = "request-panel-options";
  const restrictionPanel = "request-panel-restrictions";
  assert.equal(find(optionPanel).props.hidden, true);
  const optionButton = walk(h.render()).find((node) => node.props["aria-controls"] === optionPanel);
  const restrictionButton = walk(h.render()).find((node) => node.props["aria-controls"] === restrictionPanel);
  optionButton.props.onClick(); await h.settle();
  assert.equal(find(optionPanel).props.hidden, false);
  assert.equal(find("cooking-wishes").props.value, "неострое\nСоус отдельно");
  await h.click("Без жарки");
  await h.click("Без жарки");
  restrictionButton.props.onClick(); await h.settle();
  assert.equal(find(optionPanel).props.hidden, true);
  assert.equal(find(restrictionPanel).props.hidden, false);
  assert.equal(find("cooking-wishes").props.value, "неострое\nСоус отдельно\nБез жарки");
  void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  const call = h.calls.findLast((call) => call.url === "/api/recipes/generate");
  const body = JSON.parse(call.init.body);
  assert.equal(body.request_context, "неострое\nСоус отдельно\nБез жарки");
  assert.deepEqual(body.preferences, []);
  assert.deepEqual(body.exclusions, source.exclusions);
  assert.deepEqual(body.equipment, source.equipment);
  assert.equal(body.difficulty_max, source.difficulty_max);
  await h.resolve(call, { ...recipe }); h.unmount();
});

test("Transient сохраняет замороженные source/recipe и UUID без второго токена в кеше", async () => {
  const h = await ready(); await h.click("Сохранить в книгу");
  const call = imports(h)[0]; assert.match(key(call), UUID);
  assert.equal(call.init.method, "POST"); assert.equal(call.token, OWNER.token);
  const body = JSON.parse(call.init.body); assert.deepEqual(body.source, source);
  assert.equal(body.recipe.title, recipe.title); assert.equal(body.recipe.estimated_difficulty, 2);
  assert.equal(h.storage.get(CACHE).includes(OWNER.token), false);
  await h.resolve(call, saved()); assert.match(h.html(), /В книге рецептов ✓|Рецепт добавлен в книгу/);
  assert.equal(JSON.parse(h.storage.get(CACHE)).importKey, undefined); h.unmount();
});

test("Потерянный ответ, повтор и remount сохраняют тот же ключ и точное тело", async () => {
  const h = await ready(); await h.click("Сохранить в книгу"); const first = imports(h)[0];
  await h.reject(first, new ApiError("Связь прервалась", 0));
  await h.click("Сохранить в книгу"); const retry = imports(h)[1];
  assert.equal(key(retry), key(first)); assert.equal(retry.init.body, first.init.body);
  h.unmount(); const remount = await ready({ storage: h.storage });
  await remount.click("Сохранить в книгу"); const last = imports(remount)[0];
  assert.equal(key(last), key(first)); assert.equal(last.init.body, first.init.body);
  await remount.resolve(last, saved()); assert.equal(saves(remount).length, 0); remount.unmount();
});

test("Повторный вход того же владельца с новым токеном сохраняет pending operation", async () => {
  const h = await ready(); await h.click("Сохранить в книгу"); const first = imports(h)[0];
  await h.reject(first, new ApiError("Связь прервалась", 0)); await h.logout();
  assert.equal(JSON.parse(h.storage.get(CACHE)).importKey, key(first));
  assert.equal(h.storage.has("smartbite-token"), false);
  await h.login({ ...OWNER, token: "synthetic-new-session" }); await h.navigate("/recipes/current");
  await h.click("Сохранить в книгу"); const retry = imports(h)[1];
  assert.equal(retry.token, "synthetic-new-session"); assert.equal(key(retry), key(first));
  assert.equal(retry.init.body, first.init.body); h.unmount();
});

test("Два нажатия до render отправляют только один POST", async () => {
  const h = await ready(), handler = h.button("Сохранить в книгу").props.onClick;
  void handler(); void handler(); await h.settle(); assert.equal(imports(h).length, 1); h.unmount();
});

for (const failure of ["write", "read", "corrupt"]) test("Storage " + failure + " блокирует незащищённую запись", async () => {
  const h = await ready(); h.fail[failure] = true; await h.click("Сохранить в книгу");
  assert.equal(imports(h).length, 0); assert.match(h.html(), /Не удалось подготовить безопасное сохранение/); h.unmount();
});

test("Повреждённый ключ или другое тело в кеше не подменяют pending operation", async () => {
  for (const change of [{ importKey: "bad-key" }, { recipe: { ...recipe, title: "Другой рецепт" } }]) {
    const h = await ready(); const cache = JSON.parse(h.storage.get(CACHE)); h.storage.set(CACHE, JSON.stringify({ ...cache, ...change }));
    await h.click("Сохранить в книгу"); assert.equal(imports(h).length, 0); h.unmount();
  }
});

test("Recipe с ID сохраняется прежним PUT", async () => {
  const h = await ready({ recipe: saved(52, false) }); await h.click("Сохранить в книгу");
  assert.equal(imports(h).length, 0); assert.equal(saves(h)[0].url, "/api/recipes/52/save");
  await h.resolve(saves(h)[0], saved(52)); assert.match(h.html(), /В книге рецептов ✓/); h.unmount();
});

test("IMPORT_KEY_CONFLICT повторяется с прежним ключом без автоматического нового POST", async () => {
  const h = await ready(); await h.click("Сохранить в книгу"); const first = imports(h)[0];
  await h.reject(first, new ApiError("Конфликт", 409, "IMPORT_KEY_CONFLICT"));
  assert.equal(imports(h).length, 1); assert.doesNotMatch(h.html(), /Сохранить новую копию/);
  await h.click("Сохранить в книгу"); assert.equal(key(imports(h)[1]), key(first)); h.unmount();
});

test("IMPORT_DELETED создаёт новый ключ только после явного действия", async () => {
  const h = await ready(); await h.click("Сохранить в книгу"); const first = imports(h)[0];
  await h.reject(first, new ApiError("Удалено", 409, "IMPORT_DELETED"));
  assert.equal(imports(h).length, 1); assert.equal(JSON.parse(h.storage.get(CACHE)).importKey, key(first));
  await h.click("Сохранить новую копию"); const fresh = imports(h)[1];
  assert.notEqual(key(fresh), key(first)); assert.equal(fresh.init.body, first.init.body);
  await h.reject(fresh, new ApiError("Связь прервалась", 0));
  await h.click("Сохранить в книгу"); assert.equal(key(imports(h)[2]), key(fresh)); h.unmount();
});

test("Unsaved replay не восстанавливает избранное молча и позволяет явный PUT", async () => {
  const h = await ready(); await h.click("Сохранить в книгу"); await h.resolve(imports(h)[0], saved(63, false));
  assert.match(h.html(), /уже есть в истории, но сейчас не в избранном/); assert.doesNotMatch(h.html(), /Рецепт добавлен в книгу/);
  assert.equal(saves(h).length, 0); await h.click("Сохранить в книгу"); assert.equal(saves(h)[0].url, "/api/recipes/63/save"); h.unmount();
});

for (const value of [0, -1, 1.5, Number.MAX_SAFE_INTEGER + 1, "41"]) test("Некорректный saved.id " + value + " оставляет прежний ключ", async () => {
  const h = await ready(); await h.click("Сохранить в книгу"); const first = imports(h)[0];
  await h.resolve(first, saved(value)); assert.equal(h.navigations.length, 0);
  assert.equal(JSON.parse(h.storage.get(CACHE)).importKey, key(first));
  await h.click("Сохранить в книгу"); assert.equal(key(imports(h)[1]), key(first)); h.unmount();
});

for (const action of ["route", "query", "unmount", "identity"]) test("Поздний success/error после " + action + " не меняет состояние", async () => {
  for (const outcome of ["success", "error"]) {
    const h = await ready(); await h.click("Сохранить в книгу"); const call = imports(h)[0];
    if (action === "route") await h.navigate("/help");
    if (action === "query") await h.navigate("/recipes/current?return_to=%2Fhistory");
    if (action === "unmount") h.unmount();
    if (action === "identity") { h.storage.set("smartbite-token", OTHER.token); h.storage.set("smartbite-email", OTHER.email); }
    const before = { writes: h.writes, cache: h.storage.get(CACHE), nav: [...h.navigations] };
    if (outcome === "success") call.resolve(saved()); else call.reject(new ApiError("Старая ошибка", 401));
    await h.settle(); assert.equal(h.writes, before.writes);
    assert.equal(h.storage.get(CACHE), before.cache); assert.deepEqual(h.navigations, before.nav); h.unmount();
  }
});

test("Поздний ответ аккаунта A не возвращает его рецепт в аккаунт B", async () => {
  const h = await ready(); await h.click("Сохранить в книгу"); const call = imports(h)[0];
  await h.logout(); await h.login(OTHER); await h.navigate("/recipes/current");
  const before = { writes: h.writes, cache: h.storage.get(CACHE), nav: [...h.navigations] };
  await h.resolve(call, saved()); assert.equal(h.writes, before.writes);
  assert.equal(h.storage.get("smartbite-token"), OTHER.token);
  assert.equal(h.storage.get(CACHE), before.cache); assert.deepEqual(h.navigations, before.nav); h.unmount();
});

test("Новый результат с тем же содержимым получает новый ключ; старый finally не снимает busy", async () => {
  const h = await ready(); await h.generateAgain(); await h.click("Сохранить в книгу"); const old = imports(h)[0];
  await h.generateAgain(); assert.equal(old.init.signal.aborted, true);
  await h.click("Сохранить в книгу"); const fresh = imports(h)[1]; assert.notEqual(key(fresh), key(old));
  assert.equal(fresh.init.body, old.init.body);
  await h.resolve(old, saved(71)); assert.equal(h.button("Сохранить в книгу").props.disabled, true);
  assert.equal(fresh.init.signal.aborted, false);
  await h.resolve(fresh, saved(72)); assert.match(h.html(), /В книге рецептов ✓/);
  assert.ok(h.navigations.includes("/recipes/72")); assert.ok(!h.navigations.includes("/recipes/71")); h.unmount();
});

test("Canonical body не зависит от порядка JSON keys; гостевой результат получает ключ своего владельца", () => {
  const reorder = (value) => Object.fromEntries(Object.entries(value).reverse());
  assert.equal(library.recipeImportBody(recipe, source), library.recipeImportBody(reorder(recipe), reorder(source)));
  const map = new Map([[CACHE, JSON.stringify({ recipe, source, owner: "anonymous" })]]);
  const storage = makeStorage(map, {}), operation = library.prepareRecipeImport(storage, recipe, source, OWNER.email.toUpperCase(), nextKey);
  assert.match(operation.key, UUID); assert.equal(JSON.parse(map.get(CACHE)).owner, OWNER.email);
});

test("Save401 сразу открывает вход, сохраняя прежний ключ после подтверждения того же аккаунта", async () => {
  const h = await ready(); await h.click("Сохранить в книгу"); const first = imports(h)[0];
  await h.reject(first, new ApiError("Сессия истекла", 401));
  assert.ok(h.account()); assert.equal(h.storage.has("smartbite-token"), false);
  assert.equal(JSON.parse(h.storage.get(CACHE)).importKey, key(first));
  await h.login({ ...OWNER, token: "synthetic-reauthenticated" }); await h.navigate("/recipes/current");
  await h.click("Сохранить в книгу"); const retry = imports(h)[1];
  assert.equal(key(retry), key(first)); assert.equal(retry.init.body, first.init.body);
  assert.equal(retry.token, "synthetic-reauthenticated"); h.unmount();
});

test("Изменения формы не подменяют исходные условия сохраняемого результата", async () => {
  const h = await ready(); await h.navigate("/");
  h.editProducts("совсем другие продукты"); await h.settle(); await h.navigate("/recipes/current");
  await h.click("Сохранить в книгу");
  assert.deepEqual(JSON.parse(imports(h)[0].init.body).source, source); h.unmount();
});

test("Уточнение transient результата открывает новую операцию даже при одинаковом содержимом", async () => {
  const h = await ready(); await h.click("Сохранить в книгу"); const first = imports(h)[0];
  await h.reject(first, new ApiError("Связь прервалась", 0));
  await h.refineAgain(); await h.click("Сохранить в книгу"); const next = imports(h)[1];
  assert.notEqual(key(next), key(first)); assert.equal(next.init.body, first.init.body); h.unmount();
});

test("Регистр адреса после remount не меняет владельца или pending key", async () => {
  const h = await ready(); await h.click("Сохранить в книгу"); const first = imports(h)[0];
  await h.reject(first, new ApiError("Связь прервалась", 0)); h.storage.set("smartbite-email", OWNER.email.toUpperCase()); h.unmount();
  const next = await ready({ storage: h.storage }); await next.click("Сохранить в книгу");
  assert.equal(key(imports(next)[0]), key(first)); assert.equal(imports(next)[0].init.body, first.init.body); next.unmount();
});


test("Пожелания сохраняют каждый введённый пробел и перенос после render", async () => {
  const h = await ready({ owner: null }); await h.navigate("/"); await h.mood();
  const value = "  Хочу ужин на двоих\n\nБез остроты ";
  for (let i = 1; i <= value.length; i++) {
    h.wishes().props.onChange({ target: { value: value.slice(0, i) } }); await h.settle();
    assert.equal(h.wishes().props.value, value.slice(0, i), "Изменён символ на позиции " + i);
  }
  assert.equal(h.wishes().props.maxLength, 1000); h.unmount();
});

test("Вставка, замена и очистка пожеланий не меняют пробельные символы", async () => {
  const h = await ready({ owner: null }); await h.navigate("/"); await h.mood();
  for (const value of ["Тёплый обед\n", "Тёплый  обед\n\nСоус отдельно\n", " ", "\n\n", "", "Новый запрос "]) {
    h.wishes().props.onChange({ target: { value } }); await h.settle();
    assert.equal(h.wishes().props.value, value);
    h.render(); await h.settle(); assert.equal(h.wishes().props.value, value);
  }
  h.unmount();
});


test("После отказа генерации можно изменить диапазон сложности и повторить запрос", async () => {
  const h = await ready({ owner: null }); await h.navigate("/"); await h.mood();
  const wishes = "хочу что-нибудь с творогом, греческим йогуртом";
  h.wishes().props.onChange({ target: { value: wishes } }); await h.settle();
  h.range().props.onChange(3, 3); await h.settle();
  void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  const first = h.calls.findLast((call) => call.url === "/api/v1/recipes/generate"); assert.ok(first);
  await h.reject(first, new ApiError("В названии или шагах упомянут продукт, которого нет в списке ингредиентов.", 422));
  assert.match(h.html(), /нет в списке ингредиентов/); assert.equal(h.wishes().props.value, wishes);
  assert.equal(h.range().props.minimum, 3); assert.equal(h.range().props.maximum, 3);
  h.range().props.onChange(1, 3); await h.settle();
  assert.equal(h.range().props.minimum, 1); assert.equal(h.range().props.maximum, 3);
  void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  const retry = h.calls.findLast((call) => call.url === "/api/v1/recipes/generate"); assert.notEqual(retry, first);
  const body = JSON.parse(retry.init.body); assert.equal(body.difficulty_min, 1); assert.equal(body.difficulty_max, 3);
  assert.equal(body.description, wishes); await h.resolve(retry, { ...recipe }); h.unmount();
});


test("Личная сложность сохраняется в свой рецепт без повторного добавления в книгу", async () => {
  const h = await ready({ recipe: saved() });
  const promise = h.personalDifficulty().props.onSave(4); await h.settle();
  const call = h.calls.findLast((call) => call.url === "/api/recipes/41/difficulty"); assert.ok(call);
  assert.equal(call.init.method, "PUT"); assert.equal(call.token, OWNER.token);
  assert.deepEqual(JSON.parse(call.init.body), { personal_difficulty: 4 });
  assert.ok(call.init.signal && !call.init.signal.aborted);
  await h.resolve(call, { ...saved(), personal_difficulty: 4 }); await promise; await h.settle();
  assert.equal(h.personalDifficulty().props.recipe.personal_difficulty, 4);
  assert.equal(h.personalDifficulty().props.busy, false);
  assert.equal(imports(h).length, 0); assert.equal(saves(h).length, 0); h.unmount();
});

test("Уход со страницы отменяет сохранение сложности и поздний ответ не подменяет экран", async () => {
  const h = await ready({ recipe: saved() });
  const promise = h.personalDifficulty().props.onSave(4); await h.settle();
  const call = h.calls.findLast((call) => call.url === "/api/recipes/41/difficulty"); assert.ok(call);
  await h.navigate("/help"); assert.equal(call.init.signal.aborted, true);
  await h.resolve(call, { ...saved(), title: "Чужой поздний экран", personal_difficulty: 4 }); await promise; await h.settle();
  assert.doesNotMatch(h.html(), /Чужой поздний экран|Ваша оценка сложности сохранена/); h.unmount();
});

test("Ошибка сохранения сложности не блокирует следующий выбор", async () => {
  const h = await ready({ recipe: saved() });
  const failed = h.personalDifficulty().props.onSave(4).catch((error) => error); await h.settle();
  const first = h.calls.findLast((call) => call.url === "/api/recipes/41/difficulty"); assert.ok(first);
  await h.reject(first, new ApiError("Связь прервалась", 0)); assert.equal((await failed).status, 0);
  assert.equal(h.personalDifficulty().props.busy, false);
  const retry = h.personalDifficulty().props.onSave(null); await h.settle();
  const last = h.calls.findLast((call) => call.url === "/api/recipes/41/difficulty"); assert.notEqual(last, first);
  assert.equal(JSON.parse(last.init.body).personal_difficulty, null);
  await h.resolve(last, { ...saved(), personal_difficulty: null }); await retry; await h.settle();
  assert.equal(h.personalDifficulty().props.busy, false); h.unmount();
});

test("Из ошибки подбора гость и пользователь открывают проблему с исходным снимком", async () => {
  for (const owner of [null, OWNER]) {
    const h = await ready({ owner }); await h.navigate("/");
    h.editProducts("рис, томат\nлук"); await h.settle();
    void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
    const call = h.calls.findLast((call) => call.url === (owner ? "/api/recipes/generate" : "/api/v1/recipes/generate"));
    assert.ok(call);
    await h.reject(call, new ApiError("Попробуйте ещё раз.", 0, "NETWORK_ERROR", "synthetic-generation-failed"));
    h.editProducts("Уже другой ввод"); await h.settle();
    await h.click("Сообщить о проблеме");
    const dialog = h.feedback(); assert.ok(dialog);
    assert.equal(dialog.props.initialKind, "problem"); assert.equal(dialog.props.token, owner?.token);
    assert.equal(dialog.props.context.input.products_text, "рис, томат\nлук");
    assert.equal(dialog.props.context.requestId, "synthetic-generation-failed");
    assert.equal(dialog.props.context.errorCode, "NETWORK_ERROR");
    assert.equal(dialog.props.context.status, 0);
    dialog.props.onClose(); await h.settle(); assert.equal(h.feedback(), undefined);
    await h.click("Обратная связь"); assert.equal(h.feedback().props.initialKind, "feedback");
    h.unmount();
  }
});

test("Ошибка доработки связывает обращение с пожеланием и оставляет рецепт", async () => {
  const h = await ready({ owner: null });
  h.refinement().props.onChange({ target: { value: "Объясните шаг без духовки" } }); await h.settle();
  await h.click("Отправить пожелание →");
  const call = h.calls.findLast((call) => call.url === "/api/v1/recipes/refine"); assert.ok(call);
  await h.reject(call, new ApiError("Не удалось уточнить рецепт.", 503, "GENERATOR_TIMEOUT", "synthetic-refinement-failed"));
  await h.click("Сообщить о проблеме");
  assert.equal(h.feedback().props.initialKind, "problem");
  assert.equal(h.feedback().props.context.input.instruction, "Объясните шаг без духовки");
  assert.equal(h.feedback().props.context.requestId, "synthetic-refinement-failed");
  assert.equal(h.feedback().props.context.errorCode, "GENERATOR_TIMEOUT");
  assert.match(h.html(), /Рис с томатом/); h.unmount();
});

test("Выход закрывает обращение и не передаёт последнюю ошибку аккаунта гостю", async () => {
  const h = await ready(); await h.navigate("/");
  void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  const call = h.calls.findLast((call) => call.url === "/api/recipes/generate"); assert.ok(call);
  await h.reject(call, new ApiError("Ошибка.", 503, "GENERATOR_UNAVAILABLE", "synthetic-owner-only"));
  await h.click("Сообщить о проблеме"); assert.equal(h.feedback().props.context.requestId, "synthetic-owner-only");
  await h.logout(); assert.equal(h.feedback(), undefined);
  await h.click("Обратная связь");
  assert.equal(h.feedback().props.context, undefined); assert.equal(h.feedback().props.token, undefined);
  h.unmount();
});


// Прокрутка с auto использует CSS: html smooth обычно и auto при reduced motion.
for (const flow of ["изменить запрос", "сгенерировать", "уточнить"]) {
  test(flow + ": обработчик передаёт поведение прокрутки действующей CSS-настройке", async () => {
    const h = await ready();
    if (flow === "изменить запрос") await h.click("← Изменить запрос");
    if (flow === "сгенерировать") await h.generateAgain();
    if (flow === "уточнить") await h.refineAgain();
    assert.deepEqual(h.scrolls, [{ top: 0, behavior: "auto" }]);
    h.unmount();
  });
}

for (const owner of [null, OWNER]) test("Замена одним нажатием сохраняет условия, не передаёт черновик доработки: " + !!owner, async () => {
  const h = await ready({ owner });
  h.refinement().props.onChange({ target: { value: "Личный черновик уточнения" } }); await h.settle();
  const button = h.button("Другой рецепт по тем же вводным");
  void button.props.onClick();
  void button.props.onClick();
  await h.settle();
  const calls = h.calls.filter((call) => call.url.includes("refine"));
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, owner ? "/api/recipes/refine-transient" : "/api/v1/recipes/refine");
  const body = JSON.parse(calls[0].init.body);
  assert.equal(body.scope, "replace");
  assert.match(body.instruction, /сохранив исходные условия/);
  assert.doesNotMatch(body.instruction, /Личный черновик/);
  assert.deepEqual(body.source, source);
  assert.equal(h.panel("refine").props.hidden, true);
  assert.deepEqual(h.elementScrolls, []);
  assert.deepEqual(h.focuses, []);
  await h.resolve(calls[0], { ...recipe, title: "Новый вариант" });
  assert.match(h.html(), /Новый вариант/);
  h.unmount();
});

const refinementChoices = [
  ["Немного изменить", "adjust"],
  ["Задать вопрос", "clarify"],
];
for (const [label, scope] of refinementChoices) {
  test(label + ": выбранное состояние и настоящий запрос согласованы после переключения", async () => {
    const h = await ready();
    assert.deepEqual(h.refinementModes().map((node) => node.props["aria-pressed"]), [true, false]);
    const instruction = "Поясните шаг и оставьте соус отдельно";
    h.refinement().props.onChange({ target: { value: instruction } }); await h.settle();
    await h.click(scope === "adjust" ? "Задать вопрос" : "Немного изменить");
    await h.click(label);
    const modes = h.refinementModes();
    assert.equal(modes.length, 2);
    for (const [index, node] of modes.entries()) {
      assert.equal(node.props.type, "button");
      assert.equal(node.props["aria-pressed"], refinementChoices[index][1] === scope);
    }
    assert.equal(h.refinement().props.value, instruction);
    await h.click(scope === "clarify" ? "Отправить вопрос →" : "Отправить пожелание →");
    const call = h.calls.findLast((call) => call.url === "/api/recipes/refine-transient");
    assert.ok(call);
    const body = JSON.parse(call.init.body);
    assert.equal(body.scope, scope);
    assert.equal(body.instruction, instruction);
    assert.deepEqual(body.source.products, source.products);
    assert.deepEqual(body.source.exclusions, source.exclusions);
    await h.resolve(call, { ...recipe });
    assert.deepEqual(h.scrolls, [{ top: 0, behavior: "auto" }]);
    h.unmount();
  });
}

function personalIdeaAction(h) {
  const node = walk(h.render()).find((node) => typeof node.props.onIdea === "function");
  assert.ok(node, "Страница идей должна получить действие новой идеи");
  return node.props.onIdea;
}

test("Новая идея из библиотеки сохраняет все условия и ждёт явной генерации", async () => {
  const h = await ready({ providers: [
    { id: "default", name: "По настройкам сервера", available: true },
    { id: "gemini", name: "Gemini", available: true },
  ] });
  await h.navigate("/");
  const providerField = walk(h.render()).find((node) => node.type === "select" && node.props.id === "request-provider");
  assert.ok(providerField);
  assert.ok(walk(providerField).some((node) => node.type === "option" && node.props.value === "gemini" && !node.props.disabled));
  providerField.props.onChange({ target: { value: "gemini" } });
  const reviewLabel = walk(h.render()).find((node) => node.type === "label" && node.props.className === "profile-toggle request-review");
  const reviewField = walk(reviewLabel).find((node) => node.type === "input" && node.props.type === "checkbox");
  assert.ok(reviewField); reviewField.props.onChange({ target: { checked: true } });
  await h.settle();
  assert.equal(walk(h.render()).find((node) => node.props.id === "request-provider").props.value, "gemini");
  assert.equal(walk(h.render()).find((node) => node.type === "input" && node.props.type === "checkbox").props.checked, true);
  await h.navigate("/recommendations");
  const before = h.calls.length, focuses = h.focuses.length;
  personalIdeaAction(h)(); await h.settle();
  assert.equal(h.navigations.at(-1), "/"); assert.equal(h.calls.length, before);
  assert.equal(h.focuses.length, focuses);
  await h.navigate("/");
  assert.equal(h.wishes().props.value, "На двоих\nнеострое\nСоус отдельно");
  assert.deepEqual(h.focuses.slice(focuses), [{ id: "recipe-wishes", preventScroll: true }]);
  assert.equal(h.range().props.minimum, 1); assert.equal(h.range().props.maximum, 4);
  void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  const call = h.calls.findLast((call) => call.url === "/api/recipes/generate"); assert.ok(call);
  const body = JSON.parse(call.init.body);
  assert.equal(body.mode, "preferences"); assert.equal(body.description, "На двоих\nнеострое\nСоус отдельно");
  assert.equal(body.products_text, "рис"); assert.deepEqual(body.exclusions, ["молоко"]);
  assert.deepEqual(body.equipment, ["кастрюля"]); assert.equal(body.difficulty_min, 1); assert.equal(body.difficulty_max, 4);
  assert.equal(body.provider, "gemini"); assert.equal(body.ai_review_enabled, true); assert.equal(call.token, OWNER.token);
  await h.resolve(call, { ...recipe, mode: "preferences" }); h.unmount();
});

test("Пустые пожелания получают редактируемую идею; после отказа форма остаётся доступной", async () => {
  const h = await ready(); await h.navigate("/"); await h.mood();
  h.wishes().props.onChange({ target: { value: "" } }); await h.settle();
  await h.navigate("/recommendations"); personalIdeaAction(h)(); await h.settle(); await h.navigate("/");
  assert.match(h.wishes().props.value, /Предложи новый рецепт с учётом моих включённых вкусов и оценок/);
  const edited = "Творог  и греческий йогурт\n\nНа двоих ";
  h.wishes().props.onChange({ target: { value: edited } }); h.range().props.onChange(2, 4); await h.settle();
  void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  const call = h.calls.findLast((call) => call.url === "/api/recipes/generate"); assert.ok(call);
  await h.reject(call, new ApiError("Временная ошибка", 503));
  assert.equal(h.wishes().props.value, edited);
  h.range().props.onChange(1, 3); await h.settle();
  assert.equal(h.range().props.minimum, 1); assert.equal(h.range().props.maximum, 3);
  h.unmount();
});

test("Повторный переход к новой идее не дописывает пожелания заново", async () => {
  const h = await ready(); await h.navigate("/recommendations"); personalIdeaAction(h)(); await h.settle();
  await h.navigate("/"); const value = h.wishes().props.value;
  await h.navigate("/recommendations"); personalIdeaAction(h)(); await h.settle(); await h.navigate("/");
  assert.equal(h.wishes().props.value, value);
  assert.equal(h.calls.filter((call) => call.url === "/api/recipes/generate").length, 0); h.unmount();
});

test("Старое действие библиотеки не переносит пожелания после смены сессии", async () => {
  const h = await ready(); await h.navigate("/recommendations"); const action = personalIdeaAction(h);
  const writes = h.writes, navigations = h.navigations.length;
  h.storage.set("smartbite-token", OTHER.token); h.storage.set("smartbite-email", OTHER.email);
  action(); await h.settle();
  assert.equal(h.writes, writes); assert.equal(h.navigations.length, navigations);
  h.unmount();
});


function feedbackReports(h) {
  return walk(h.render()).find((node) => typeof node.props.onLogin === "function" && typeof node.props.onNew === "function" && typeof node.props.token === "string");
}

test("Страница своих обращений требует вход и не подменяется формой генерации", async () => {
  const h = await ready({ owner: null }); await h.navigate("/feedback");
  assert.match(h.html(), /Войдите в аккаунт/); assert.doesNotMatch(h.html(), /С чего начнём/);
  assert.equal(feedbackReports(h), undefined); h.unmount();
});

test("Профиль открывает свои обращения, а навигация не стирает условия рецепта", async () => {
  const h = await ready(); await h.navigate("/"); await h.mood();
  const wishes = h.wishes().props.value, minimum = h.range().props.minimum, maximum = h.range().props.maximum;
  const before = h.calls.length; await h.navigate("/profile");
  const profile = walk(h.render()).find((node) => node.type === Profile); assert.ok(profile.props.onViewFeedback);
  profile.props.onViewFeedback(); await h.settle(); assert.equal(h.navigations.at(-1), "/feedback");
  assert.equal(h.calls.length, before); await h.navigate("/feedback");
  const reports = feedbackReports(h); assert.ok(reports); assert.equal(reports.props.token, OWNER.token);
  reports.props.onNew(); await h.settle(); assert.equal(h.feedback().props.token, OWNER.token);
  h.feedback().props.onClose(); await h.settle(); await h.navigate("/");
  assert.equal(h.wishes().props.value, wishes); assert.equal(h.range().props.minimum, minimum); assert.equal(h.range().props.maximum, maximum);
  assert.equal(h.calls.filter((call) => call.url.includes("/recipes/generate")).length, 0); h.unmount();
});

test("Истёкшая сессия открывает повторный вход с возвратом к своим обращениям", async () => {
  const h = await ready(); await h.navigate("/feedback");
  feedbackReports(h).props.onLogin(OWNER.token); await h.settle();
  assert.equal(h.storage.has("smartbite-token"), false); assert.equal(h.navigations.at(-1), "/feedback");
  assert.ok(h.account());
  await h.account().props.onAuthenticated({ access_token: OTHER.token, email: OTHER.email }); await h.settle();
  assert.equal(h.storage.get("smartbite-token"), OTHER.token);
  assert.equal(feedbackReports(h).props.token, OTHER.token); h.unmount();
});

test("Старые действия личных обращений не стирают новую сессию и не открывают форму", async () => {
  const h = await ready(); await h.navigate("/feedback"); const props = feedbackReports(h).props;
  const before = h.navigations.length;
  h.storage.set("smartbite-token", OTHER.token); h.storage.set("smartbite-email", OTHER.email);
  props.onLogin(OWNER.token); props.onNew(); await h.settle();
  assert.equal(h.storage.get("smartbite-token"), OTHER.token); assert.equal(h.navigations.length, before);
  assert.equal(h.feedback(), undefined); h.unmount();
});

test("Переход из отправленной формы закрывает её и открывает список без генерации", async () => {
  const h = await ready(); await h.click("Обратная связь");
  const before = h.calls.length, dialog = h.feedback(); assert.equal(typeof dialog.props.onViewReports, "function");
  dialog.props.onViewReports(); await h.settle();
  assert.equal(h.feedback(), undefined); assert.equal(h.navigations.at(-1), "/feedback"); assert.equal(h.calls.length, before); h.unmount();
});

for (const owner of [null, OWNER]) test(`Понятная HTTP 422 сохраняет пожелания, пробелы и диапазон для исправления (${owner ? "аккаунт" : "гость"})`, async () => {
  const h = await ready({ owner }); await h.navigate("/"); await h.mood();
  const wishes = "Синтетическое пожелание  с пробелами\nСоус отдельно\n";
  h.wishes().props.onChange({ target: { value: wishes } }); await h.settle();
  h.range().props.onChange(2, 4); await h.settle();
  void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  const endpoint = owner ? "/api/recipes/generate" : "/api/v1/recipes/generate";
  const first = h.calls.findLast((call) => call.url === endpoint); assert.ok(first);
  const apiModule = load("api.ts", {}, { process: { env: { NEXT_PUBLIC_API_URL: "" } } });
  const message = apiModule.requestValidationMessage([
    { loc: ["body", "description"], type: "string_too_long", input: "PRIVATE_INPUT" },
  ], endpoint);
  await h.reject(first, new ApiError(message, 422));
  assert.match(h.html(), /Пожелания к рецепту.*сократите текст/);
  assert.doesNotMatch(h.html(), /PRIVATE_INPUT/);
  assert.equal(h.wishes().props.value, wishes);
  assert.equal(h.range().props.minimum, 2); assert.equal(h.range().props.maximum, 4);
  assert.equal(h.calls.filter((call) => call.url === endpoint).length, 1);
  const corrected = "Исправленное пожелание  с пробелами\n";
  h.wishes().props.onChange({ target: { value: corrected } }); await h.settle();
  h.range().props.onChange(1, 3); await h.settle();
  void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  const retry = h.calls.findLast((call) => call.url === endpoint); assert.notEqual(retry, first);
  assert.equal(JSON.parse(retry.init.body).description, corrected.trim());
  assert.equal(JSON.parse(retry.init.body).difficulty_min, 1);
  assert.equal(JSON.parse(retry.init.body).difficulty_max, 3);
  await h.resolve(retry, { ...recipe }); h.unmount();
});

for (const owner of [null, OWNER]) test("Ошибка замены показана один раз, рецепт и ввод остаются: " + !!owner, async () => {
  const h = await ready({ owner });
  const instruction = "Другой способ приготовления";
  h.refinement().props.onChange({ target: { value: instruction } }); await h.settle();
  const cacheBefore = h.storage.get(CACHE);
  await h.click("Другой рецепт по тем же вводным");
  const call = h.calls.findLast((call) => call.url.includes("refine")); assert.ok(call);
  await h.reject(call, new ApiError("Сервис не ответил вовремя.", 0, "CLIENT_TIMEOUT", "synthetic-water-check"));
  const html = h.html();
  assert.equal((html.match(/Сервис не ответил вовремя\./g) || []).length, 1);
  assert.equal((html.match(/role="alert"/g) || []).length, 1);
  assert.match(html, /Текущий рецепт остался на экране/);
  assert.match(html, /Рис с томатом/);
  assert.equal(h.refinement().props.value, instruction);
  assert.equal(h.storage.get(CACHE), cacheBefore);
  assert.equal(h.personalDifficulty().props.busy, false);
  await h.click("Сообщить о проблеме");
  assert.equal(h.feedback().props.context.requestId, "synthetic-water-check");
  assert.equal(h.feedback().props.context.input.instruction, JSON.parse(call.init.body).instruction);
  h.feedback().props.onClose(); await h.settle();
  const callsBefore = h.calls.filter((call) => call.url.includes("refine")).length;
  await h.click("Другой рецепт по тем же вводным");
  const retry = h.calls.findLast((call) => call.url.includes("refine"));
  assert.notEqual(retry, call);
  assert.equal(h.calls.filter((call) => call.url.includes("refine")).length, callsBefore + 1);
  await h.resolve(retry, { ...recipe });
  assert.doesNotMatch(h.html(), /Сервис не ответил вовремя/);
  h.unmount();
});

test("Ошибка подбора остаётся в форме без скрытой копии в прежней карточке", async () => {
  const h = await ready();
  await h.navigate("/");
  void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  const call = h.calls.findLast((call) => call.url === "/api/recipes/generate"); assert.ok(call);
  await h.reject(call, new ApiError("Не получилось подобрать рецепт под этот запрос.", 422, "RECIPE_REFUSED", "synthetic-refused-id"));
  const html = h.html();
  assert.equal((html.match(/Не получилось подобрать рецепт под этот запрос\./g) || []).length, 1);
  assert.match(html, /Ваш запрос остался в форме/);
  assert.doesNotMatch(html, /Текущий рецепт остался на экране|synthetic-refused-id|Сообщить о проблеме/);
  assert.match(html, /class="request-note" role="status"/);
  h.unmount();
});

test("Ошибка открытия рецепта видна и без карточки результата", async () => {
  const h = await ready();
  await h.navigate("/recipes/999");
  const call = h.calls.findLast((call) => call.url === "/api/recipes/999"); assert.ok(call);
  await h.reject(call, new ApiError("Синтетическая ошибка открытия.", 404));
  const html = h.html();
  assert.equal((html.match(/Синтетическая ошибка открытия\./g) || []).length, 1);
  assert.equal((html.match(/role="alert"/g) || []).length, 1);
  assert.doesNotMatch(html, /Текущий рецепт остался на экране/);
  h.unmount();
});

async function beginLifecycleFlight(h, flow) {
  if (flow === "generate") {
    await h.navigate("/");
    h.editProducts("рис, томат"); await h.settle();
    void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  } else {
    h.refinement().props.onChange({ target: { value: "Оставьте соус отдельно" } }); await h.settle();
    await h.click("Отправить пожелание →");
  }
  const call = h.calls.findLast((call) => flow === "generate" ? call.url.endsWith("/generate") : call.url.includes("refine"));
  assert.ok(call); assert.ok(call.init.signal);
  return call;
}

for (const flow of ["generate", "refine"]) {
  for (const owner of [null, OWNER]) {
    for (const move of ["route", "query", "unmount"]) {
      for (const outcome of ["success", "error"]) {
        test(flow + ": поздний " + outcome + " после " + move + ", аккаунт=" + !!owner, async () => {
          const h = await ready({ owner });
          const call = await beginLifecycleFlight(h, flow);
          const body = call.init.body;
          if (move === "route") await h.navigate("/help");
          if (move === "query") await h.navigate((flow === "generate" ? "/" : "/recipes/current") + "?return_to=%2Fhistory");
          if (move === "unmount") h.unmount();
          assert.equal(call.init.signal.aborted, true);
          const before = { writes: h.writes, cache: h.storage.get(CACHE), nav: [...h.navigations], scrolls: [...h.scrolls] };
          if (outcome === "success") await h.resolve(call, { ...recipe, title: "Поздний чужой результат" });
          else await h.reject(call, new ApiError("Поздняя ошибка запроса", 503, "GENERATOR_TIMEOUT", "synthetic-late"));
          assert.equal(h.writes, before.writes);
          assert.equal(h.storage.get(CACHE), before.cache);
          assert.deepEqual(h.navigations, before.nav);
          assert.deepEqual(h.scrolls, before.scrolls);
          assert.doesNotMatch(h.html(), /Поздний чужой результат|Поздняя ошибка запроса/);
          assert.equal(call.init.body, body);
          assert.equal(h.calls.filter((row) => row.url === call.url).length, 1);
          if (move !== "unmount") h.unmount();
        });
      }
    }
    for (const outcome of ["success", "error"]) {
      test(flow + ": смена сохранённого владельца подавляет " + outcome + ", аккаунт=" + !!owner, async () => {
        const h = await ready({ owner });
        const call = await beginLifecycleFlight(h, flow);
        h.storage.set("smartbite-token", OTHER.token); h.storage.set("smartbite-email", OTHER.email);
        const before = { cache: h.storage.get(CACHE), nav: [...h.navigations], scrolls: [...h.scrolls] };
        if (outcome === "success") await h.resolve(call, { ...recipe, title: "Результат старого владельца" });
        else await h.reject(call, new ApiError("Ошибка старого владельца", 401, "UNAUTHORIZED", "synthetic-previous-owner"));
        assert.equal(h.storage.get(CACHE), before.cache);
        assert.deepEqual(h.navigations, before.nav);
        assert.deepEqual(h.scrolls, before.scrolls);
        assert.doesNotMatch(h.html(), /Результат старого владельца|Ошибка старого владельца/);
        assert.equal(flow === "generate" ? h.submitBusy() : h.personalDifficulty().props.busy, false);
        await h.click("Обратная связь");
        assert.equal(h.feedback().props.context, undefined);
        h.unmount();
      });
    }
    test(flow + ": двойной вызов обработчика отправляет один запрос, аккаунт=" + !!owner, async () => {
      const h = await ready({ owner });
      let action;
      if (flow === "generate") {
        await h.navigate("/");
        action = h.form().props.onSubmit;
        void action({ preventDefault() {} }); void action({ preventDefault() {} });
      } else {
        h.refinement().props.onChange({ target: { value: "Поясните шаг" } }); await h.settle();
        action = h.button("Отправить пожелание →").props.onClick;
        void action(); void action();
      }
      await h.settle();
      const calls = h.calls.filter((row) => flow === "generate" ? row.url.endsWith("/generate") : row.url.includes("refine"));
      assert.equal(calls.length, 1);
      await h.reject(calls[0], new ApiError("Синтетический отказ", 422));
      assert.equal(flow === "generate" ? h.submitBusy() : h.personalDifficulty().props.busy, false);
      h.unmount();
    });
  }

  test(flow + ": завершение старого запроса не снимает занятость нового", async () => {
    const h = await ready();
    const old = await beginLifecycleFlight(h, flow);
    await h.navigate("/help");
    const next = await beginLifecycleFlight(h, "generate");
    assert.notEqual(next, old);
    assert.equal(h.submitBusy(), true);
    await h.reject(old, new ApiError("Поздняя ошибка отменённого запроса", 503));
    assert.equal(h.submitBusy(), true);
    assert.doesNotMatch(h.html(), /Поздняя ошибка отменённого запроса/);
    await h.resolve(next, { ...recipe, title: "Новый актуальный результат" });
    assert.equal(h.submitBusy(), false);
    await h.navigate(h.navigations.at(-1));
    assert.match(h.html(), /Новый актуальный результат/);
    assert.equal(JSON.parse(h.storage.get(CACHE)).recipe.title, "Новый актуальный результат");
    h.unmount();
  });
}

test("Регистр email не отменяет результат того же аккаунта", async () => {
  const h = await ready();
  const call = await beginLifecycleFlight(h, "generate");
  h.storage.set("smartbite-email", OWNER.email.toUpperCase());
  await h.resolve(call, { ...recipe, title: "Свой результат" });
  await h.navigate(h.navigations.at(-1));
  assert.match(h.html(), /Свой результат/);
  assert.equal(JSON.parse(h.storage.get(CACHE)).recipe.title, "Свой результат");
  h.unmount();
});

test("Недоступная проверка сессии даёт понятную ошибку до отправки", async () => {
  const h = await ready(); await h.navigate("/");
  const get = h.storage.get.bind(h.storage);
  h.storage.get = (name) => { if (name === "smartbite-token") throw new Error("synthetic storage unavailable"); return get(name); };
  void h.form().props.onSubmit({ preventDefault() {} }); await h.settle();
  assert.equal(h.calls.filter((row) => row.url.endsWith("/generate")).length, 0);
  assert.match(h.html(), /Сессия изменилась или недоступна/);
  assert.doesNotMatch(h.html(), /synthetic storage unavailable/);
  h.storage.get = get;
  h.unmount();
});

for (const owner of [null, OWNER]) test("Доработка передаёт токен текущего владельца, аккаунт=" + !!owner, async () => {
  const h = await ready({ owner });
  const call = await beginLifecycleFlight(h, "refine");
  assert.equal(call.url, owner ? "/api/recipes/refine-transient" : "/api/v1/recipes/refine");
  assert.equal(call.token, owner?.token);
  assert.equal(call.init.signal.aborted, false);
  await h.resolve(call, { ...recipe });
  assert.equal(h.personalDifficulty().props.busy, false);
  h.unmount();
});

test("Сохранённый рецепт дорабатывается по маршруту владельца с его токеном", async () => {
  const h = await ready({ recipe: saved() });
  const call = await beginLifecycleFlight(h, "refine");
  assert.equal(call.url, "/api/recipes/41/refine");
  assert.equal(call.token, OWNER.token);
  assert.equal(call.init.signal.aborted, false);
  await h.resolve(call, saved(42));
  assert.equal(JSON.parse(h.storage.get(CACHE)).recipe.id, 42);
  h.unmount();
});

test("Открытие подбора из меню или по прямому адресу не предлагает вернуться к кэшированному рецепту", async () => {
  const h = await ready({ owner: null });
  const nav = walk(h.render()).find((node) => node.props["aria-label"] === "Подобрать");
  assert.equal(nav.props.href, "/");
  nav.props.onClick();
  await h.navigate("/");
  assert.match(h.html(), /id="request-title"/);
  assert.doesNotMatch(h.html(), /К текущему рецепту →/);
  const cold = await ready({ owner: null });
  await cold.navigate("/?edit=request");
  assert.doesNotMatch(cold.html(), /К текущему рецепту →/);
  h.unmount();
  cold.unmount();
});

test("Явное изменение запроса сохраняет черновик и фокус при возврате к рецепту", async () => {
  const h = await ready({ owner: null });
  await h.click("← Изменить запрос");
  assert.equal(h.navigations.at(-1), "/?edit=request");
  await h.navigate(h.navigations.at(-1));
  await h.mood();
  const draft = "Курица и  овощи\nНа двоих";
  h.wishes().props.onChange({ target: { value: draft } });
  h.range().props.onChange(2, 4);
  await h.settle();
  const calls = h.calls.length;
  assert.doesNotMatch(h.html(), /id="recipe-title"/);
  await h.click("К текущему рецепту →");
  assert.equal(h.navigations.at(-1), "/recipes/current");
  await h.navigate(h.navigations.at(-1));
  assert.match(h.html(), /<h1 id="recipe-title".*Рис с томатом/);
  assert.doesNotMatch(h.html(), /id="request-title"|recipe-wishes/);
  await h.click("← Изменить запрос");
  assert.equal(h.navigations.at(-1), "/?edit=request");
  await h.navigate(h.navigations.at(-1));
  assert.equal(h.wishes().props.value, draft);
  assert.equal(h.range().props.minimum, 2);
  assert.equal(h.range().props.maximum, 4);
  assert.equal(h.calls.length, calls);
  assert.deepEqual(h.focuses.slice(-2), [
    { id: "recipe-title", preventScroll: true }, { id: "request-title", preventScroll: true },
  ]);
  h.unmount();
});

test("Отказ подбора при изменении запроса оставляет черновик и возврат к исходному рецепту", async () => {
  const h = await ready({ owner: null });
  await h.click("← Изменить запрос");
  await h.navigate(h.navigations.at(-1));
  const draft = "Курица,\n  помидоры";
  const previous = h.storage.get(CACHE);
  h.editProducts(draft);
  await h.settle();
  void h.form().props.onSubmit({ preventDefault() {} });
  await h.settle();
  const call = h.calls.findLast((entry) => entry.url.endsWith("/generate"));
  assert.equal(JSON.parse(call.init.body).products_text, draft);
  assert.equal(h.submitBusy(), true);
  await h.reject(call, new ApiError("Уточните состав", 422));
  assert.equal(h.storage.get(CACHE), previous);
  assert.match(h.html(), /Уточните состав/);
  assert.match(h.html(), /Курица,\n  помидоры/);
  assert.equal(h.submitBusy(), false);
  assert.deepEqual(h.navigations, ["/?edit=request"]);
  await h.click("К текущему рецепту →");
  await h.navigate(h.navigations.at(-1));
  assert.match(h.html(), /Рис с томатом/);
  assert.doesNotMatch(h.html(), /Уточните состав/);
  h.unmount();
});

test("Дочитывание того же сохранённого рецепта сохраняет черновик на странице подбора", async () => {
  const existing = { ...saved(41), input_products: ["рис"] };
  const h = await ready({ recipe: existing });
  const libraryAddress = "/favorites?" + new URLSearchParams({ q: "рис", page: "2", kcal_max: "500" });
  const recipeAddress = "/recipes/41?return_to=" + encodeURIComponent(libraryAddress);
  await h.navigate(recipeAddress);
  const initialRead = h.calls.findLast((entry) => entry.url === "/api/recipes/41");
  await h.resolve(initialRead, existing);
  await h.click("← Изменить запрос");
  await h.navigate(h.navigations.at(-1));
  h.editProducts("Томат,\n  курица");
  await h.settle();
  await h.click("К текущему рецепту →");
  assert.equal(h.navigations.at(-1), recipeAddress);
  await h.navigate(h.navigations.at(-1));
  const read = h.calls.findLast((entry) => entry.url === "/api/recipes/41");
  assert.ok(read);
  await h.resolve(read, { ...existing, title: "Тёплый рис" });
  assert.match(h.html(), /Тёплый рис/);
  assert.doesNotMatch(h.html(), /id="request-title"/);
  await h.click("← Изменить запрос");
  await h.navigate(h.navigations.at(-1));
  assert.match(h.html(), /Томат,\n  курица/);
  h.unmount();
});

test("В левом меню доступен профиль, а новый вход в подбор закрывает возврат из редактирования", async () => {
  const h = await ready();
  await h.click("← Изменить запрос");
  await h.navigate(h.navigations.at(-1));
  assert.match(h.html(), /К текущему рецепту →/);
  const findLabel = (label) => walk(h.render()).find((node) => node.props["aria-label"] === label);
  const toggle = findLabel("Развернуть меню");
  assert.equal(toggle.props["aria-expanded"], false);
  toggle.props.onClick();
  await h.settle();
  assert.equal(findLabel("Свернуть меню").props["aria-expanded"], true);
  assert.equal(findLabel("Мой профиль").props.href, "/profile");
  const mobileToggle = () => walk(h.render()).find((node) => node.props.className?.includes("workspace-mobile-toggle"));
  assert.equal(mobileToggle().props["aria-expanded"], false);
  mobileToggle().props.onClick();
  await h.settle();
  assert.equal(mobileToggle().props["aria-expanded"], true);
  const sidebar = walk(h.render()).find((node) => node.type === "header");
  sidebar.props.onKeyDown({ key: "Escape" });
  await h.settle();
  assert.equal(mobileToggle().props["aria-expanded"], false);
  findLabel("Подобрать").props.onClick();
  await h.navigate("/");
  assert.doesNotMatch(h.html(), /К текущему рецепту →/);
  h.unmount();
});

test("На главной один список из трёх последних рецептов аккаунта; карточка открывает рецепт", async () => {
  const history = [41, 42, 43, 44].map((id) => ({ ...saved(id), title: "Рецепт " + id }));
  const h = await ready({ history });
  await h.navigate("/");
  const recent = walk(h.render()).filter((node) => node.type === "aside" && node.props["aria-labelledby"] === "recent-recipes-title");
  assert.equal(recent.length, 1);
  assert.equal(walk(recent[0]).find((node) => text(node) === "Вся история →" && node.props.href).props.href, "/history");
  const cards = walk(recent[0]).filter((node) => node.type === "button");
  assert.equal(cards.length, 3);
  assert.deepEqual(cards.map((card) => text(card).slice(0, 9)), ["Рецепт 41", "Рецепт 42", "Рецепт 43"]);
  void cards[0].props.onClick();
  await h.settle();
  const read = h.calls.findLast((entry) => entry.url === "/api/recipes/41");
  assert.equal(read.token, OWNER.token);
  await h.resolve(read, history[0]);
  assert.equal(h.navigations.at(-1), "/recipes/41");
  for (const options of [{}, { history, owner: null }]) {
    const empty = await ready(options);
    await empty.navigate("/");
    assert.doesNotMatch(empty.html(), /Недавние рецепты/);
    empty.unmount();
  }
  h.unmount();
});

test("Ошибка загрузки недавних рецептов предлагает повтор и освобождает место после пустого ответа", async () => {
  let attempts = 0;
  const h = await ready({ readHistory: () => ++attempts === 1 ? Promise.reject(new Error("offline")) : Promise.resolve({ items: [] }) });
  await h.navigate("/");
  assert.match(h.html(), /Не удалось загрузить профиль и историю/);
  await h.click("Повторить загрузку");
  assert.equal(attempts, 2);
  assert.doesNotMatch(h.html(), /Недавние рецепты|Повторить загрузку/);
  h.unmount();
});

test("Из избранного рецепт открывается отдельно, а кнопка назад восстанавливает адрес списка", async () => {
  const h = await ready();
  const address = "/favorites?q=рис&page=2&kcal_max=500";
  await h.navigate(address);
  const component = walk(h.render()).find((node) => typeof node.props.onOpen === "function" && node.props.kind === "saved");
  assert.ok(component);
  void component.props.onOpen(saved(41), address);
  await h.settle();
  const read = h.calls.findLast((entry) => entry.url === "/api/recipes/41");
  await h.resolve(read, saved(41));
  const destination = h.navigations.at(-1);
  assert.equal(new URL(destination, "https://synthetic.example.test").pathname, "/recipes/41");
  await h.navigate(destination);
  const reread = h.calls.findLast((entry) => entry.url === "/api/recipes/41");
  await h.resolve(reread, saved(41));
  assert.match(h.html(), /<h1 id="recipe-title"/);
  assert.doesNotMatch(h.html(), /id="request-title"/);
  await h.click("← К списку с фильтрами");
  const back = new URL(h.navigations.at(-1), "https://synthetic.example.test");
  assert.equal(back.pathname, "/favorites");
  assert.equal(back.searchParams.get("q"), "рис");
  assert.equal(back.searchParams.get("page"), "2");
  assert.equal(back.searchParams.get("kcal_max"), "500");
  h.unmount();
});

test("Явный переход к подбору отменяет ожидающий рецепт из недавних даже на той же странице", async () => {
  const item = { ...saved(41), title: "Задержанный рецепт" };
  const h = await ready({ history: [item] });
  await h.navigate("/");
  await h.click("Задержанный рецептИз продуктов дома↗");
  const read = h.calls.findLast((entry) => entry.url === "/api/recipes/41");
  const choose = walk(h.render()).find((node) => node.props["aria-label"] === "Подобрать");
  choose.props.onNavigate();
  await h.settle();
  await h.resolve(read, item);
  assert.deepEqual(h.navigations, []);
  assert.equal(JSON.parse(h.storage.get(CACHE)).recipe.id, null);
  assert.equal(read.init.signal.aborted, true);
  assert.equal(h.submitBusy(), false);
  h.unmount();
});

for (const [from, to, result] of [
  ["/favorites?q=рис", "/favorites?q=курица", "success"],
  ["/history", "/profile", "error"],
]) {
  test("Поздний ответ открытия " + from + " не меняет другой экран или фильтр", async () => {
    const h = await ready();
    await h.navigate(from);
    const library = walk(h.render()).find((node) => typeof node.props.onOpen === "function" && node.props.kind);
    void library.props.onOpen(saved(41), from);
    await h.settle();
    const read = h.calls.findLast((entry) => entry.url === "/api/recipes/41");
    const cache = h.storage.get(CACHE);
    await h.navigate(to);
    if (result === "success") await h.resolve(read, { ...saved(41), title: "Поздний результат" });
    else await h.reject(read, new ApiError("Поздняя ошибка", 404));
    assert.deepEqual(h.navigations, []);
    assert.equal(h.storage.get(CACHE), cache);
    assert.equal(read.init.signal.aborted, true);
    assert.doesNotMatch(h.html(), /Поздний результат|Поздняя ошибка/);
    h.unmount();
  });
}

test("Ответ истории прежней сессии не записывается в кэш новой", async () => {
  const h = await ready();
  await h.navigate("/history");
  const library = walk(h.render()).find((node) => node.props.kind === "history");
  void library.props.onOpen(saved(41), "/history");
  await h.settle();
  const read = h.calls.findLast((entry) => entry.url === "/api/recipes/41");
  const before = h.storage.get(CACHE);
  h.storage.set("smartbite-token", OTHER.token);
  h.storage.set("smartbite-email", OTHER.email);
  await h.resolve(read, saved(41));
  assert.equal(read.token, OWNER.token);
  assert.equal(h.storage.get(CACHE), before);
  assert.deepEqual(h.navigations, []);
  h.unmount();
});

test("Ошибка открытия видна в избранном; после неё можно заново выбрать рецепт", async () => {
  const h = await ready();
  const address = "/favorites?q=рис";
  await h.navigate(address);
  const open = walk(h.render()).find((node) => node.props.kind === "saved").props.onOpen;
  void open(saved(41), address);
  void open(saved(41), address);
  await h.settle();
  const reads = () => h.calls.filter((entry) => entry.url === "/api/recipes/41");
  assert.equal(reads().length, 1);
  await h.reject(reads()[0], new ApiError("Рецепт недоступен сейчас.", 404));
  assert.match(h.html(), /role="alert">Рецепт недоступен сейчас\./);
  assert.doesNotMatch(h.html(), /Ваш запрос остался в форме/);
  assert.deepEqual(h.navigations, []);
  void walk(h.render()).find((node) => node.props.kind === "saved").props.onOpen(saved(41), address);
  await h.settle();
  assert.equal(reads().length, 2);
  assert.doesNotMatch(h.html(), /Рецепт недоступен сейчас/);
  await h.resolve(reads()[1], saved(41));
  assert.equal(new URL(h.navigations.at(-1), "https://synthetic.example.test").pathname, "/recipes/41");
  h.unmount();
});
