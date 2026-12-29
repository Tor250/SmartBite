const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

class ApiError extends Error {
  constructor(message, status, code = "") { super(message); this.status = status; this.code = code; }
}
const OWNER = { token: "synthetic-owner-a", email: "reader-a@example.test" };
const OTHER = { token: "synthetic-owner-b", email: "reader-b@example.test" };
const CACHE = "smartbite-shared-imports-v1";
let uuidSequence = 0;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const AccountStub = () => React.createElement("p", null, "Форма входа");
const ActionsStub = () => React.createElement("p", null, "Сохранение рецепта");
const Ingredients = load("RecipeIngredients.tsx", { "./ShoppingCost": { default: () => null }, "./shopping-list": load("shopping-list.ts", {}, {}, true) });

function load(filename, dependencies, globals = {}, named = false) {
  const source = readFileSync(path.join(__dirname, "../app", filename), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const exports = {};
  vm.runInNewContext(compiled, { exports, Error, AbortController, ...globals,
    require(name) {
      if (Object.prototype.hasOwnProperty.call(dependencies, name)) return dependencies[name];
      if (name === "react" || name === "react/jsx-runtime") return require(name);
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  return named ? exports : exports.default;
}
function walk(value) {
  if (Array.isArray(value)) return value.flatMap(walk);
  if (!React.isValidElement(value)) return [];
  return [value, ...walk(value.props.children)];
}
function text(value) {
  if (value == null || typeof value === "boolean") return "";
  if (Array.isArray(value)) return value.map(text).join("");
  return React.isValidElement(value) ? text(value.props.children) : String(value);
}
function storedOwner(storage, owner) {
  if (owner) {
    storage.set("smartbite-token", owner.token);
    storage.set("smartbite-email", owner.email);
  } else {
    storage.delete("smartbite-token");
    storage.delete("smartbite-email");
  }
}
function publicRecipe(changes = {}) {
  return { title: "Рис с томатом", ingredients: [{ name: "рис", quantity: "100 г" }],
    steps: [{ instruction: "Приготовьте рис.", duration_minutes: 20 }],
    preparation_time_minutes: 20, missing_products: [], warning: "Проверка состава ограничена.",
    estimated_difficulty: 2, ...changes };
}

// Настоящие обработчики и hooks; API, storage и маршрутизатор полностью синтетические.
function harness(options = {}) {
  const storage = options.storage || new Map();
  if (options.owner) storedOwner(storage, options.owner);
  const local = new Map(), slots = [], pending = new Map(), calls = [], navigations = [], listeners = new Map();
  let share = options.share || (options.page ? "A".repeat(32) : "synthetic-shared-one");
  let cursor = 0, dirty = false, tree, writes = 0;
  const storageFailure = {};
  const changed = (a, b) => !a || !b || a.length !== b.length || a.some((value, i) => !Object.is(value, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const index = cursor++;
      if (!slots[index]) slots[index] = { value: typeof initial === "function" ? initial() : initial };
      return [slots[index].value, (update) => {
        const value = typeof update === "function" ? update(slots[index].value) : update;
        if (!Object.is(value, slots[index].value)) { slots[index].value = value; dirty = true; writes++; }
      }];
    },
    useRef(initial) {
      const index = cursor++;
      if (!slots[index]) slots[index] = { value: { current: initial } };
      return slots[index].value;
    },
    useEffect(effect, deps) {
      const index = cursor++;
      const slot = slots[index] || (slots[index] = {});
      if (changed(slot.deps, deps)) { slot.deps = deps; pending.set(index, effect); }
    },
  };
  const makeStorage = (values) => ({
    getItem(key) { if (values === storage && key === CACHE && storageFailure.read) throw new Error("synthetic read"); return values.get(key) ?? null; },
    setItem(key, value) { if (values === storage && key === CACHE && storageFailure.write) throw new Error("synthetic write"); return values.set(key, values === storage && key === CACHE && storageFailure.corrupt ? "{}" : String(value)); },
    removeItem: (key) => values.delete(key),
  });
  const window = {
    sessionStorage: makeStorage(storage), localStorage: makeStorage(local),
    addEventListener(name, callback) { listeners.set(name, callback); },
    removeEventListener(name, callback) { if (listeners.get(name) === callback) listeners.delete(name); },
  };
  const dependencies = {
    "./public-recipe": load("shared/[token]/public-recipe.ts", {}, {}, true),
    "../../SkipLink": { default: load("SkipLink.tsx", {}) },
    react: hooks,
    "next/navigation": { useParams: () => ({ token: share }), useRouter: () => ({ push: (href) => navigations.push(href) }) },
    "./AccountAccess": { default: AccountStub },
    "../../SharedRecipeActions": { default: ActionsStub },
    "../../RecipeIngredients": { default: Ingredients },
    "../../design-presets": { DEFAULT_DESIGN: "synthetic-design" },
    "../../recipe-context": { DIFFICULTY: ["Легко", "Несложно", "Средне", "Сложно", "Очень сложно"] },
  };
  const fakeApi = { ApiError, api(url, init = {}, token) {
    let resolve, reject;
    const promise = new Promise((done, fail) => { resolve = done; reject = fail; });
    calls.push({ url, init, token, resolve, reject });
    return promise;
  } };
  dependencies["./api"] = fakeApi;
  dependencies["../../api"] = fakeApi;
  const Component = load(options.page ? "shared/[token]/SharedRecipeClient.tsx" : "SharedRecipeActions.tsx", dependencies, {
    window, document: { body: { dataset: {} } },
    crypto: { randomUUID: () => "00000000-0000-4000-8000-" + String(++uuidSequence).padStart(12, "0") },
  });
  function render() { cursor = 0; dirty = false; tree = Component({ shareToken: share, initial: options.initial }); return tree; }
  async function settle() {
    let idle = 0;
    for (let turn = 0; turn < 40; turn++) {
      let work = false;
      if (dirty || !tree) { render(); work = true; }
      if (pending.size) {
        const effects = [...pending.entries()]; pending.clear(); work = true;
        for (const [index, effect] of effects) {
          slots[index].cleanup?.();
          slots[index].cleanup = effect();
        }
      }
      await Promise.resolve();
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 4) return;
    }
    assert.fail("Синтетические эффекты не стабилизировались");
  }
  render();
  const result = {
    storage, storageFailure, calls, navigations, render, settle,
    get writes() { return writes; },
    html: () => renderToStaticMarkup(tree),
    ingredients: () => walk(tree).find(node => node.type === Ingredients),
    button(label) {
      const node = walk(tree).find((node) => node.type === "button" && text(node) === label);
      assert.ok(node, "Нет кнопки: " + label);
      return node;
    },
    async click(label) {
      const button = result.button(label);
      assert.ok(!button.props.disabled, "Кнопка отключена: " + label);
      button.props.onClick();
      await settle();
    },
    account() {
      const node = walk(tree).find((node) => node.type === AccountStub);
      assert.ok(node, "Нужна форма входа на той же странице");
      return node;
    },
    async authenticate(owner = OWNER) {
      await result.account().props.onAuthenticated({ access_token: owner.token, email: owner.email });
      await settle();
    },
    async resolve(index, value) { assert.ok(calls[index]); calls[index].resolve(value); await settle(); },
    async reject(index, error) { assert.ok(calls[index]); calls[index].reject(error); await settle(); },
    updateShare(value) { share = value; return render(); },
    updateOwner(owner) { storedOwner(storage, owner); return render(); },
    focus() { listeners.get("focus")?.(); return settle(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
  return result;
}
async function ready(owner = OWNER, options = {}) {
  const h = harness({ ...options, owner });
  await h.settle();
  assert.equal(h.calls[0].url, "/api/profile");
  assert.equal(h.calls[0].token, owner.token);
  await h.resolve(0, { email: owner.email });
  return h;
}
const imports = (h) => h.calls.filter((call) => call.url.endsWith("/import"));
const key = (call) => call.init.headers["Idempotency-Key"];

test("Гость входит на общей странице, после подтверждения профиля сохраняет и открывает свою копию", async () => {
  const h = harness();
  await h.settle();
  assert.equal(h.calls.length, 0);
  await h.click("Сохранить в избранное");
  assert.match(h.html(), /После входа сохраним этот рецепт/);
  await h.authenticate();
  assert.equal(h.storage.get("smartbite-token"), OWNER.token);
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].url, "/api/profile");
  assert.equal(imports(h).length, 0);
  await h.resolve(0, { email: OWNER.email });
  assert.equal(imports(h).length, 1);
  const saved = imports(h)[0];
  assert.equal(saved.token, OWNER.token);
  assert.deepEqual(JSON.parse(saved.init.body), {});
  assert.equal(saved.init.method, "POST");
  assert.match(key(saved), UUID);
  saved.resolve({ id: 17, is_saved: true, author_email: "private-author@example.test", review: "PRIVATE_REVIEW", personal_difficulty: 5 });
  await h.settle();
  assert.match(h.html(), /Рецепт сохранён в ваше избранное/);
  assert.match(h.html(), /ваша отдельная копия/);
  assert.doesNotMatch(h.html(), /private-author|PRIVATE_REVIEW|synthetic-owner/);
  await h.click("Открыть и оценить");
  assert.deepEqual(h.navigations, ["/recipes/17?return_to=%2Ffavorites"]);
});

test("Существующая сессия проверяется; просмотр не отправляет сохранение, генерацию или почту", async () => {
  const h = harness({ owner: OWNER });
  await h.settle();
  assert.equal(h.button("Проверяем вход…").props.disabled, true);
  assert.equal(h.calls.length, 1);
  assert.equal(imports(h).length, 0);
  await h.resolve(0, { email: OWNER.email });
  assert.equal(imports(h).length, 0);
  await h.click("Сохранить в избранное");
  assert.equal(h.calls.length, 2);
  assert.equal(imports(h)[0].url, "/api/shared/recipes/synthetic-shared-one/import");
  assert.equal(imports(h)[0].init.signal.aborted, false);
  assert.equal(h.button("Сохраняем…").props.disabled, true);
});

test("Потерянный ответ повторяется с тем же ключом в этой вкладке и после перезагрузки", async () => {
  const h = await ready();
  await h.click("Сохранить в избранное");
  const original = key(imports(h)[0]);
  await h.reject(1, new ApiError("NETWORK_PRIVATE", 0));
  assert.doesNotMatch(h.html(), /NETWORK_PRIVATE/);
  await h.click("Сохранить в избранное");
  assert.equal(key(imports(h)[1]), original);
  await h.reject(2, new ApiError("LOST_REPLY", 0));
  h.unmount();
  const reloaded = await ready(OWNER, { storage: h.storage });
  await reloaded.click("Сохранить в избранное");
  assert.equal(key(imports(reloaded)[0]), original);
  await reloaded.resolve(1, { id: 33, is_saved: true });
  assert.match(reloaded.html(), /Рецепт сохранён/);
});

test("Два нажатия до следующего render отправляют только один запрос", async () => {
  const h = await ready();
  const click = h.button("Сохранить в избранное").props.onClick;
  click(); click();
  await h.settle();
  assert.equal(imports(h).length, 1);
  await h.resolve(1, { id: 34, is_saved: true });
  assert.equal(h.navigations.length, 0);
  assert.match(h.html(), /Открыть и оценить/);
});

test("Новый владелец скрывает прежний результат до effect, поздний 401 не удаляет его сессию", async () => {
  const h = await ready();
  await h.click("Сохранить в избранное");
  const old = imports(h)[0], oldKey = key(old);
  h.updateOwner(OTHER);
  assert.doesNotMatch(h.html(), /Сохраняем|Рецепт сохранён|Моё избранное/);
  await h.settle();
  assert.equal(old.init.signal.aborted, true);
  old.reject(new ApiError("PRIVATE_OLD_ACCOUNT", 401));
  await h.settle();
  assert.equal(h.storage.get("smartbite-token"), OTHER.token);
  assert.equal(h.storage.get("smartbite-email"), OTHER.email);
  const profile = h.calls.findIndex((call) => call.url === "/api/profile" && call.token === OTHER.token);
  await h.resolve(profile, { email: OTHER.email });
  await h.click("Сохранить в избранное");
  assert.notEqual(key(imports(h)[1]), oldKey);
  assert.equal(imports(h)[1].token, OTHER.token);
  assert.doesNotMatch(h.html(), /PRIVATE_OLD_ACCOUNT/);
});

test("Сохранённая копия владельца A и старый обработчик перехода недоступны владельцу B", async () => {
  const h = await ready();
  await h.click("Сохранить в избранное");
  await h.resolve(1, { id: 55, is_saved: true });
  const staleOpen = h.button("Открыть и оценить").props.onClick;
  h.updateOwner(OTHER);
  assert.doesNotMatch(h.html(), /Открыть и оценить|Рецепт сохранён/);
  staleOpen();
  assert.deepEqual(h.navigations, []);
});

test("Переход по другой ссылке отменяет прежний импорт и не применяет поздний успех", async () => {
  const h = await ready();
  await h.click("Сохранить в избранное");
  const old = imports(h)[0];
  h.updateShare("synthetic-second-link");
  assert.doesNotMatch(h.html(), /Сохраняем|Открыть и оценить/);
  await h.settle();
  assert.equal(old.init.signal.aborted, true);
  old.resolve({ id: 66, is_saved: true });
  await h.settle();
  assert.doesNotMatch(h.html(), /Открыть и оценить|Рецепт сохранён/);
  assert.deepEqual(h.navigations, []);
});

test("Закрытая страница игнорирует поздние успешный ответ и ошибку без новых записей состояния", async () => {
  for (const failure of [false, true]) {
    const h = await ready();
    await h.click("Сохранить в избранное");
    const pending = imports(h)[0];
    h.unmount();
    const writes = h.writes;
    assert.equal(pending.init.signal.aborted, true);
    if (failure) pending.reject(new ApiError("LATE_FAILURE", 401)); else pending.resolve({ id: 77, is_saved: true });
    await h.settle();
    assert.equal(h.writes, writes);
    assert.equal(h.storage.get("smartbite-token"), OWNER.token);
    assert.deepEqual(h.navigations, []);
  }
});

test("Отозванная ссылка, конфликт ключа и исключения показывают локальную безопасную ошибку", async () => {
  for (const [status, code, message] of [
    [404, "", /Ссылка больше не действует/],
    [409, "IMPORT_KEY_CONFLICT", /Проверьте избранное/],
    [422, "RECIPE_BLOCKED", /проверку ваших исключений/],
  ]) {
    const h = await ready();
    await h.click("Сохранить в избранное");
    await h.reject(1, new ApiError("PRIVATE_ERROR_DETAIL", status, code));
    assert.match(h.html(), message);
    assert.doesNotMatch(h.html(), /PRIVATE_ERROR_DETAIL|Открыть и оценить/);
    assert.equal(h.button("Сохранить в избранное").props.disabled, false);
    assert.equal(h.storage.get("smartbite-token"), OWNER.token);
    assert.deepEqual(h.navigations, []);
  }
});

test("Удалённая копия не воссоздаётся автоматически; явное сохранение новой получает новый ключ", async () => {
  const h = await ready();
  await h.click("Сохранить в избранное");
  const previous = key(imports(h)[0]);
  await h.reject(1, new ApiError("DELETED_PRIVATE", 409, "IMPORT_DELETED"));
  assert.equal(imports(h).length, 1);
  assert.match(h.html(), /копия была удалена/);
  await h.click("Сохранить новую копию");
  assert.notEqual(key(imports(h)[1]), previous);
  await h.reject(2, new ApiError("RESPONSE_LOST", 0));
  const replacement = key(imports(h)[1]);
  await h.click("Сохранить в избранное");
  assert.equal(key(imports(h)[2]), replacement);
});

test("401 во время сохранения предлагает вход и продолжает тот же запрос того же владельца", async () => {
  const h = await ready();
  await h.click("Сохранить в избранное");
  const previous = key(imports(h)[0]);
  await h.reject(1, new ApiError("TOKEN_EXPIRED", 401));
  assert.equal(h.storage.has("smartbite-token"), false);
  assert.match(h.html(), /Сессия истекла/);
  h.account();
  await h.authenticate({ ...OWNER, token: "synthetic-refreshed-a" });
  const profile = h.calls.findIndex((call) => call.url === "/api/profile" && call.token === "synthetic-refreshed-a");
  await h.resolve(profile, { email: OWNER.email });
  assert.equal(imports(h).length, 2);
  assert.equal(key(imports(h)[1]), previous);
  assert.equal(imports(h)[1].token, "synthetic-refreshed-a");
});

test("Отмена входа и смена ссылки не принимают позднюю авторизацию и не сохраняют рецепт", async () => {
  for (const cancel of [true, false]) {
    const h = harness();
    await h.settle();
    await h.click("Сохранить в избранное");
    const lateAuth = h.account().props.onAuthenticated;
    if (cancel) await h.click("Отмена"); else { h.updateShare("another-share"); await h.settle(); }
    await lateAuth({ access_token: OWNER.token, email: OWNER.email });
    await h.settle();
    assert.equal(h.storage.has("smartbite-token"), false);
    assert.equal(imports(h).length, 0);
  }
});

test("Владелец ключа подтверждается профилем, несовпадающий cached email не определяет владельца", async () => {
  const previous = "00000000-0000-4000-8000-999999999999";
  const storage = new Map([[CACHE, JSON.stringify([{ owner: OWNER.email, share: "synthetic-shared-one", key: previous }])]]);
  const h = harness({ storage, owner: OWNER });
  await h.settle();
  await h.resolve(0, { email: OTHER.email });
  assert.equal(imports(h).length, 0);
  assert.equal(h.storage.get("smartbite-email"), OTHER.email);
  assert.equal(h.calls[1].url, "/api/profile");
  await h.resolve(1, { email: OTHER.email });
  await h.click("Сохранить в избранное");
  assert.notEqual(key(imports(h)[0]), previous);
});

test("Сбой проверки профиля не разрешает импорт; явный повтор восстанавливает сценарий", async () => {
  const h = harness({ owner: OWNER });
  await h.settle();
  await h.reject(0, new ApiError("PRIVATE_PROFILE", 503));
  assert.equal(imports(h).length, 0);
  assert.match(h.html(), /Не удалось проверить вход/);
  assert.doesNotMatch(h.html(), /PRIVATE_PROFILE/);
  await h.click("Повторить проверку входа");
  await h.resolve(1, { email: OWNER.email });
  await h.click("Сохранить в избранное");
  assert.equal(imports(h).length, 1);
});

test("Кеш ограничен, проверяет UUID и не хранит дубликат токена или данные рецепта", async () => {
  const entries = Array.from({ length: 20 }, (_, i) => ({
    owner: OWNER.email, share: "old-" + i, key: "00000000-0000-4000-8000-" + String(i).padStart(12, "0"),
  }));
  const storage = new Map([[CACHE, JSON.stringify(entries)]]);
  const h = await ready(OWNER, { storage });
  await h.click("Сохранить в избранное");
  const saved = h.storage.get(CACHE);
  assert.ok(JSON.parse(saved).length <= 12);
  assert.match(key(imports(h)[0]), UUID);
  assert.doesNotMatch(saved, /synthetic-owner|access_token|not-an-uuid|ingredients/);
});

test("SSR не читает сессию и не раскрывает ссылку, ключ, почту, профиль или сохранённый результат", () => {
  const Component = load("SharedRecipeActions.tsx", {
    "next/navigation": { useRouter: () => ({ push: () => assert.fail("SSR navigation") }) },
    "./AccountAccess": { default: AccountStub },
    "./api": { ApiError, api: () => assert.fail("SSR API") },
  });
  const html = renderToStaticMarkup(React.createElement(Component, { shareToken: "PRIVATE_SHARE_TOKEN" }));
  assert.match(html, /Сохраните рецепт себе/);
  assert.doesNotMatch(html, /PRIVATE_SHARE_TOKEN|example.test|Открыть и оценить|Рецепт сохранён/);
});

test("Публичная карточка выводит только публичные поля и включает независимый блок сохранения", async () => {
  const h = harness({ page: true });
  await h.settle();
  await h.resolve(0, publicRecipe({
    author_email: "PRIVATE_AUTHOR", request_exclusions: ["PRIVATE_EXCLUSION"],
    request_context: "PRIVATE_CONTEXT", review: "PRIVATE_REVIEW", personal_difficulty: 5,
    taste_score: 1, clarity_score: 2, presentation_receipt: "PRIVATE_RECEIPT",
  }));
  assert.match(h.html(), /Рис с томатом|Приготовьте рис/);
  assert.doesNotMatch(h.html(), /PRIVATE_AUTHOR|PRIVATE_EXCLUSION|PRIVATE_CONTEXT|PRIVATE_REVIEW|PRIVATE_RECEIPT/);
  assert.equal(h.calls.length, 1);
  assert.match(h.html(), /Сохранение рецепта/);
});

test("Публичная страница скрывает прежнюю карточку и ошибку в render до effect при смене token", async () => {
  const h = harness({ page: true });
  await h.settle();
  await h.resolve(0, publicRecipe());
  h.updateShare("B".repeat(32));
  assert.doesNotMatch(h.html(), /Рис с томатом|Сохранение рецепта/);
  assert.match(h.html(), /Открываем рецепт/);
  await h.settle();
  await h.reject(1, new ApiError("PRIVATE_BACKEND_DETAIL", 404));
  assert.match(h.html(), /Эта ссылка больше не работает/);
  assert.doesNotMatch(h.html(), /PRIVATE_BACKEND_DETAIL/);
  h.updateShare("C".repeat(32));
  assert.doesNotMatch(h.html(), /Эта ссылка больше не работает|Рецепт недоступен/);
  assert.match(h.html(), /Открываем рецепт/);
});

test("Поздний ответ публичной страницы игнорируется после навигации и закрытия", async () => {
  const h = harness({ page: true });
  await h.settle();
  const first = h.calls[0];
  h.updateShare("B".repeat(32));
  await h.settle();
  assert.equal(first.init.signal.aborted, true);
  first.resolve(publicRecipe({ title: "OLD_PRIVATE_CARD" }));
  await h.settle();
  assert.doesNotMatch(h.html(), /OLD_PRIVATE_CARD/);
  const second = h.calls[1];
  h.unmount();
  const writes = h.writes;
  second.resolve(publicRecipe({ title: "CLOSED_CARD" }));
  await h.settle();
  assert.equal(h.writes, writes);
});

test("Unsaved replay открывает прежнюю историю и не возвращает избранное без действия", async () => {
  const h = await ready(); await h.click("Сохранить в избранное");
  await h.resolve(1, { id: 86, is_saved: false });
  assert.match(h.html(), /уже есть в истории, но сейчас не в избранном/);
  assert.doesNotMatch(h.html(), /Рецепт сохранён в ваше избранное/);
  assert.equal(h.calls.filter((call) => call.init.method === "PUT").length, 0);
  await h.click("Открыть и оценить");
  assert.deepEqual(h.navigations, ["/recipes/86?return_to=%2Fhistory"]); h.unmount();
});

for (const failure of ["read", "write", "corrupt"]) test("Shared storage " + failure + " блокирует POST", async () => {
  const h = await ready(); h.storageFailure[failure] = true; await h.click("Сохранить в избранное");
  assert.equal(imports(h).length, 0); assert.match(h.html(), /Разрешите хранение данных этой вкладки/); h.unmount();
});

test("Повреждённый ключ текущего owner/share не вращается автоматически", async () => {
  for (const raw of ["{", "{}", JSON.stringify([{ owner: OWNER.email, share: "synthetic-shared-one", key: "bad-key" }])]) {
    const h = await ready(); h.storage.set(CACHE, raw); await h.click("Сохранить в избранное");
    assert.equal(imports(h).length, 0); assert.equal(h.storage.get(CACHE), raw); h.unmount();
  }
});

test("Неудачная подготовка новой копии сохраняет явную кнопку; потеря ответа нового POST не вращает ключ", async () => {
  const h = await ready(); await h.click("Сохранить в избранное"); const original = key(imports(h)[0]);
  await h.reject(1, new ApiError("Удалено", 409, "IMPORT_DELETED"));
  h.storageFailure.write = true; await h.click("Сохранить новую копию");
  assert.equal(imports(h).length, 1); assert.ok(h.button("Сохранить новую копию"));
  h.storageFailure.write = false; await h.click("Сохранить новую копию"); const fresh = key(imports(h)[1]);
  assert.notEqual(fresh, original); await h.reject(2, new ApiError("Ответ потерян", 0));
  await h.click("Сохранить в избранное"); assert.equal(key(imports(h)[2]), fresh); h.unmount();
});

test("Неполный ответ без is_saved не подтверждает сохранение и не теряет прежний ключ", async () => {
  const h = await ready(); await h.click("Сохранить в избранное"); const original = key(imports(h)[0]);
  await h.resolve(1, { id: 87 }); assert.doesNotMatch(h.html(), /Рецепт сохранён/);
  await h.click("Сохранить в избранное"); assert.equal(key(imports(h)[1]), original); h.unmount();
});

test("Начальный рецепт доступен до эффектов и не требует второго GET", async () => {
  const token = "A".repeat(32);
  const initial = { token, snapshot: { kind: "available", recipe: publicRecipe() } };
  const page = harness({ page: true, initial });
  assert.match(page.html(), /Рис с томатом/);
  assert.match(page.html(), /Сохранение рецепта/);
  await page.settle();
  assert.equal(page.calls.length, 0);
  page.updateShare("D".repeat(32));
  assert.doesNotMatch(page.html(), /Рис с томатом|Сохранение рецепта/);
  await page.settle();
  assert.equal(page.calls.length, 1);
  assert.equal(page.calls[0].url, "/api/shared/recipes/" + "D".repeat(32));
  await page.resolve(0, publicRecipe({ title: "Тыквенный суп" }));
  assert.match(page.html(), /Тыквенный суп/);
});

test("Отозванная ссылка не повторяет GET без нажатия; неверная даже не запрашивается", async () => {
  const token = "A".repeat(32);
  const initial = { token, snapshot: { kind: "unavailable" } };
  const page = harness({ page: true, initial });
  assert.match(page.html(), /Эта ссылка больше не работает/);
  await page.settle();
  assert.equal(page.calls.length, 0);
  await page.click("Попробовать ещё раз");
  assert.equal(page.calls.length, 1);
  await page.reject(0, new ApiError("PRIVATE", 410));
  assert.match(page.html(), /Эта ссылка больше не работает/);
  assert.doesNotMatch(page.html(), /PRIVATE/);
  page.updateShare("../bad");
  await page.settle();
  assert.doesNotMatch(page.html(), /Попробовать ещё раз|Сохранение рецепта/);
  assert.equal(page.calls.length, 1);
});

test("При временном сбое SSR клиент пробует публичный API без сессии, повреждённый ответ не ломает страницу", async () => {
  const initial = { token: "A".repeat(32), snapshot: { kind: "retry" } };
  const page = harness({ page: true, initial, owner: OWNER });
  await page.settle();
  assert.equal(page.calls.length, 1);
  assert.equal(page.calls[0].token, undefined);
  assert.equal(page.calls[0].init.credentials, "omit");
  await page.resolve(0, { title: "Чужая карточка", steps: null });
  assert.match(page.html(), /Не удалось открыть рецепт/);
  assert.doesNotMatch(page.html(), /Чужая карточка|Сохранение рецепта/);
  await page.click("Попробовать ещё раз");
  await page.resolve(1, publicRecipe());
  assert.match(page.html(), /Рис с томатом/);
});

test("Получатель ссылки составляет список из всех ингредиентов независимо от запасов автора", async () => {
  const page = harness({ page: true });
  await page.settle();
  await page.resolve(0, publicRecipe({ missing_products: ["PRIVATE_AUTHOR_MISSING"],
    input_products: ["PRIVATE_AUTHOR_STOCK"] }));
  assert.equal(page.ingredients().props.missing, undefined);
  assert.match(page.html(), /Список покупок/);
  assert.match(page.html(), /100 г/);
  assert.doesNotMatch(page.html(), /PRIVATE_AUTHOR/);
  page.unmount();
});
