const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function load(filename, dependencies = {}, globals = {}) {
  const source = readFileSync(path.join(__dirname, "../app", filename), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const exports = {};
  vm.runInNewContext(compiled, { exports, URL, URLSearchParams, Intl, AbortController, ...globals,
    require: (name) => {
      if (Object.prototype.hasOwnProperty.call(dependencies, name)) return dependencies[name];
      if (name === "react" || name === "react/jsx-runtime") return require(name);
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  return exports;
}
const filters = load("library-filters.ts");
const library = load("recipe-library.ts");
const context = load("recipe-context.ts");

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
function row(id, title = "Рис из книги") {
  return { id, title, mode: "from_products", is_saved: true, ingredients: [{ name: "рис", quantity: "100 г" }],
    steps: [], preparation_time_minutes: 20, missing_products: [], warning: "Синтетическая проверка",
    generator: "ai", estimated_difficulty: 4, personal_difficulty: 2, kcal_per_serving: 0, nutrition_servings: 2 };
}
function result(items, changes = {}) {
  return { items, total: items.length, pages: 1, page: 1, page_size: 12, ...changes };
}

// Запускаются реальные функции компонента и его эффекты; сеть, часы и маршрутизатор синтетические.
function harness(address = "/history?q=рис", token = "synthetic-owner") {
  let currentUrl = new URL(address, "https://smartbite.invalid");
  const opened = [], navigations = [], requests = [], timers = new Map(), slots = [];
  let props = { token, kind: currentUrl.pathname === "/favorites" ? "saved" : "history",
    onOpen: (...args) => opened.push(args), onNew: () => { newRecipes++; } };
  let newRecipes = 0, cursor = 0, dirty = true, tree, nextTimer = 0, writes = 0;
  const pending = new Map();
  const changed = (a, b) => !a || !b || a.length !== b.length || a.some((value, i) => !Object.is(value, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const index = cursor++;
      if (!slots[index]) slots[index] = { value: typeof initial === "function" ? initial() : initial };
      return [slots[index].value, (value) => {
        const next = typeof value === "function" ? value(slots[index].value) : value;
        if (!Object.is(next, slots[index].value)) { slots[index].value = next; dirty = true; writes++; }
      }];
    },
    useMemo(create, deps) {
      const index = cursor++;
      if (!slots[index] || changed(slots[index].deps, deps)) slots[index] = { value: create(), deps };
      return slots[index].value;
    },
    useEffect(effect, deps) {
      const index = cursor++;
      const slot = slots[index] || (slots[index] = {});
      if (changed(slot.deps, deps)) { slot.deps = deps; pending.set(index, effect); }
    },
  };
  const router = {
    push: (href) => navigations.push({ method: "push", href }),
    replace: (href) => navigations.push({ method: "replace", href }),
  };
  const component = load("RecipeLibrary.tsx", {
    "./RecipeTags": { default: () => null },
    react: hooks,
    "next/link": { default: (values) => React.createElement("a", values, values.children) },
    "next/navigation": { useRouter: () => router, useSearchParams: () => new URLSearchParams(currentUrl.search) },
    "./recipe-library": library, "./recipe-context": context, "./library-filters": filters,
    "./api": { api: (url, init, owner) => {
      let resolve, reject;
      const promise = new Promise((done, fail) => { resolve = done; reject = fail; });
      requests.push({ url, init, owner, resolve, reject });
      return promise;
    } },
  }, {
    setTimeout: (callback) => { const id = ++nextTimer; timers.set(id, callback); return id; },
    clearTimeout: (id) => timers.delete(id),
  }).default;

  function render() { cursor = 0; dirty = false; tree = component(props); return tree; }
  async function settle() {
    let idle = 0;
    for (let turn = 0; turn < 30; turn++) {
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
      if (idle >= 3) return;
    }
    assert.fail("Синтетические эффекты не стабилизировались");
  }
  render();
  return {
    requests, opened, navigations,
    get tree() { return tree; }, get newRecipes() { return newRecipes; }, get writes() { return writes; },
    html: () => renderToStaticMarkup(tree),
    render, settle,
    update(changes = {}, address) {
      props = { ...props, ...changes };
      if (address) {
        currentUrl = new URL(address, currentUrl);
        props.kind = currentUrl.pathname === "/favorites" ? "saved" : "history";
      }
      return render();
    },
    buttons: () => walk(tree).filter((node) => node.type === "button"),
    button(label) {
      const found = walk(tree).find((node) => node.type === "button" && text(node).includes(label));
      assert.ok(found, "Нет кнопки: " + label);
      return found;
    },
    async openFilters() {
      const toggle = walk(tree).find((node) => node.props.id === "library-filter-toggle");
      assert.ok(toggle);
      if (!toggle.props["aria-expanded"]) { toggle.props.onClick(); await settle(); }
    },
    async addFilter(group) {
      await this.openFilters();
      const picker = walk(tree).find((node) => node.props.id === "library-filter-type");
      assert.ok(picker);
      picker.props.onChange({ target: { value: group } }); await settle();
    },
    runTimers() { const queued = [...timers.values()]; timers.clear(); for (const callback of queued) callback(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
}

test("Пользователь открывает карточку с условиями, листает и возвращается на первую страницу без потери фильтров", async () => {
  const address = "/history?page=2&q=рис&mode=from_products&created_to=2026-12-19&timezone=UTC&difficulty_min=2&time_max=30";
  const h = harness(address);
  await h.settle();
  assert.equal(h.requests.length, 1);
  const request = new URL(h.requests[0].url, "https://smartbite.invalid");
  assert.equal(request.searchParams.get("page"), "2");
  assert.equal(request.searchParams.get("kind"), "history");
  assert.equal(request.searchParams.get("timezone"), "UTC");
  h.requests[0].resolve(result([row(9)], { page: 2, pages: 3, total: 25 }));
  await h.settle();
  assert.match(h.html(), /0 ккал/);
  assert.match(h.html(), /ваша оценка/);
  h.button("Рис из книги").props.onClick();
  assert.equal(h.opened[0][0].id, 9);
  const back = new URL(h.opened[0][1], "https://smartbite.invalid");
  for (const key of ["page", "q", "mode", "created_to", "timezone", "difficulty_min", "time_max"]) {
    assert.equal(back.searchParams.get(key), new URL(address, back).searchParams.get(key));
  }
  assert.equal(filters.libraryReturn(h.opened[0][1]), h.opened[0][1]);
  h.button("Далее").props.onClick();
  const next = h.navigations.at(-1);
  assert.equal(next.method, "push");
  assert.equal(new URL(next.href, back).searchParams.get("page"), "3");
  h.update({}, next.href);
  await h.settle();
  h.requests[1].resolve(result([], { page: 3, pages: 2, total: 13 }));
  await h.settle();
  const first = walk(h.tree).find((node) => text(node) === "Первая страница" && node.props.href);
  assert.ok(first);
  const target = new URL(first.props.href, back);
  assert.equal(target.searchParams.has("page"), false);
  assert.equal(target.searchParams.get("created_to"), "2026-12-19");
  assert.equal(target.searchParams.get("q"), "рис");
});

test("Изменение фильтра требует применения, сбрасывает страницу, а полный сброс очищает URL", async () => {
  const h = harness("/favorites?page=2&q=рис&difficulty_min=2");
  await h.settle();
  h.requests[0].resolve(result([row(1)], { page: 2, pages: 2, total: 13 }));
  await h.settle();
  await h.addFilter("mode");
  const modeLabel = walk(h.tree).find((node) => node.type === "label" && text(node).includes("Как подбирали рецепт"));
  const mode = walk(modeLabel).find((node) => node.type === "select");
  mode.props.onChange({ target: { value: "preferences" } });
  await h.settle();
  assert.equal(h.navigations.length, 0);
  walk(h.tree).find((node) => node.type === "form").props.onSubmit({ preventDefault() {} });
  const applied = new URL(h.navigations.at(-1).href, "https://smartbite.invalid");
  assert.equal(applied.searchParams.get("mode"), "preferences");
  assert.equal(applied.searchParams.get("q"), "рис");
  assert.equal(applied.searchParams.get("difficulty_min"), "2");
  assert.equal(applied.searchParams.has("page"), false);
  h.update({}, applied.href); await h.settle();
  h.requests.at(-1).resolve(result([])); await h.settle();
  assert.match(h.html(), /Ничего не нашлось/);
  h.button("Сбросить").props.onClick();
  assert.equal(h.navigations.at(-1).href, "/favorites");
  h.update({}, "/favorites");
  assert.doesNotMatch(h.html(), /Ничего не нашлось/);
  await h.settle();
  const reset = new URL(h.requests.at(-1).url, "https://smartbite.invalid");
  assert.equal(reset.searchParams.has("q"), false);
  assert.equal(reset.searchParams.has("mode"), false);
  assert.equal(reset.searchParams.has("difficulty_min"), false);
});

test("Быстрый ввод поиска отменяет прежний debounce и не отправляет генерацию или сохранение", async () => {
  const h = harness("/history?page=2&q=рис");
  await h.settle();
  h.requests[0].resolve(result([row(1)], { page: 2, pages: 2, total: 13 }));
  await h.settle();
  const search = () => walk(h.tree).find((node) => node.type === "input" && node.props.type === "search");
  search().props.onChange({ target: { value: "том" } }); await h.settle();
  search().props.onChange({ target: { value: "томат" } }); await h.settle();
  h.runTimers();
  assert.equal(h.navigations.length, 1);
  const target = new URL(h.navigations[0].href, "https://smartbite.invalid");
  assert.equal(target.searchParams.get("q"), "томат");
  assert.equal(target.searchParams.has("page"), false);
  assert.equal(h.requests.length, 1);
  assert.ok(h.requests.every((request) => request.url.startsWith("/api/recipes/page?")));
});

for (const change of [
  { title: "аккаунта", props: { token: "other-owner" } },
  { title: "поиска", address: "/history?q=томат" },
  { title: "раздела", address: "/favorites?q=рис" },
]) {
  test("Смена " + change.title + " скрывает прежние карточки ещё до запуска эффектов", async () => {
    const h = harness();
    await h.settle();
    h.requests[0].resolve(result([row(1, "PRIVATE_OLD_SNAPSHOT")]));
    await h.settle();
    assert.match(h.html(), /PRIVATE_OLD_SNAPSHOT/);
    h.update(change.props || {}, change.address);
    assert.doesNotMatch(h.html(), /PRIVATE_OLD_SNAPSHOT/);
    assert.match(h.html(), /role="status"/);
    await h.settle();
    h.requests.at(-1).resolve(result([row(2, "CURRENT_SNAPSHOT")]));
    await h.settle();
    assert.match(h.html(), /CURRENT_SNAPSHOT/);
    assert.doesNotMatch(h.html(), /PRIVATE_OLD_SNAPSHOT/);
  });
}

for (const failure of [false, true]) {
  test("Поздний " + (failure ? "отказ" : "ответ") + " старого аккаунта и поиска не заменяет новый результат", async () => {
    const h = harness("/history?q=рис", "first-owner");
    await h.settle();
    const previous = h.requests[0];
    h.update({ token: "second-owner" }, "/history?q=томат");
    await h.settle();
    assert.equal(previous.init.signal.aborted, true);
    assert.equal(h.requests[1].owner, "second-owner");
    h.requests[1].resolve(result([row(2, "NEW_OWNER_RESULT")]));
    await h.settle();
    if (failure) previous.reject(new Error("OLD_OWNER_FAILURE"));
    else previous.resolve(result([row(1, "OLD_OWNER_RESULT")]));
    await h.settle();
    assert.match(h.html(), /NEW_OWNER_RESULT/);
    assert.doesNotMatch(h.html(), /OLD_OWNER_RESULT|OLD_OWNER_FAILURE|role="alert"/);
  });
}

test("Ошибка сети даёт локальный повтор; успешный повтор показывает одну карточку, не пустую книгу", async () => {
  const h = harness("/favorites?q=рис");
  await h.settle();
  h.requests[0].reject(new Error("synthetic network failure"));
  await h.settle();
  assert.match(h.html(), /role="alert"/);
  assert.doesNotMatch(h.html(), /Здесь будут любимые рецепты|class="library-card"/);
  h.button("Повторить загрузку").props.onClick();
  h.render();
  assert.doesNotMatch(h.html(), /role="alert"/);
  await h.settle();
  assert.equal(h.requests.length, 2);
  h.requests[1].resolve(result([row(7)])); await h.settle();
  assert.equal((h.html().match(/class="library-card"/g) || []).length, 1);
  assert.doesNotMatch(h.html(), /role="alert"/);
  h.button("Новый рецепт").props.onClick();
  assert.equal(h.newRecipes, 1);
});

test("Размонтирование отменяет запрос; поздний результат не записывает состояние компонента", async () => {
  const h = harness();
  await h.settle();
  const previous = h.requests[0];
  h.unmount();
  const writes = h.writes;
  assert.equal(previous.init.signal.aborted, true);
  previous.resolve(result([row(1, "AFTER_UNMOUNT")]));
  await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
  assert.equal(h.writes, writes);
});

test("Выбор оценки вкуса применяется явно, сохраняет остальные фильтры и сбрасывает страницу", async () => {
  const h = harness("/favorites?page=2&q=рис&difficulty_min=2&time_max=30");
  await h.settle();
  h.requests[0].resolve(result([row(1)], { page: 2, total: 14, pages: 2 })); await h.settle();
  await h.addFilter("taste");
  const label = walk(h.tree).find((node) => node.type === "label" && text(node).startsWith("Моя оценка вкуса"));
  const select = walk(label).find((node) => node.type === "select"); assert.ok(select);
  assert.deepEqual(walk(select).filter((node) => node.type === "option").map((node) => node.props.value),
    ["any", "high", "medium", "low", "unrated"]);
  select.props.onChange({ target: { value: "high" } }); await h.settle();
  assert.equal(h.navigations.length, 0); assert.equal(h.requests.length, 1);
  walk(h.tree).find((node) => node.type === "form").props.onSubmit({ preventDefault() {} }); await h.settle();
  const address = h.navigations.at(-1).href, params = new URL(address, "https://smartbite.invalid").searchParams;
  assert.equal(params.get("taste"), "high"); assert.equal(params.get("q"), "рис");
  assert.equal(params.get("difficulty_min"), "2"); assert.equal(params.get("time_max"), "30"); assert.equal(params.has("page"), false);
  h.update({}, address); await h.settle();
  assert.equal(new URL(h.requests.at(-1).url, "https://smartbite.invalid").searchParams.get("taste"), "high");
  h.requests.at(-1).resolve(result([{ ...row(2), taste_score: 4 }], { total: 13, pages: 2 })); await h.settle();
  assert.match(text(h.button("Рис из книги")), /Моя оценка вкуса: 4\/5/);
  h.button("Рис из книги").props.onClick();
  assert.equal(new URL(h.opened.at(-1)[1], "https://smartbite.invalid").searchParams.get("taste"), "high");
  h.button("Далее").props.onClick(); assert.equal(new URL(h.navigations.at(-1).href, "https://smartbite.invalid").searchParams.get("taste"), "high");
  h.button("Сбросить").props.onClick(); assert.equal(h.navigations.at(-1).href, "/favorites");
  h.update({}, "/favorites"); await h.settle();
  assert.equal(new URL(h.requests.at(-1).url, "https://smartbite.invalid").searchParams.has("taste"), false);
  assert.ok(h.requests.every((request) => request.url.startsWith("/api/recipes/page?"))); h.unmount();
});

test("Карточка отличает оценку вкуса от её отсутствия и не показывает ноль", async () => {
  const h = harness("/history?taste=unrated"); await h.settle();
  h.requests[0].resolve(result([row(1, "Без оценки"), { ...row(2, "Неверная старая оценка"), taste_score: 0 }])); await h.settle();
  assert.match(text(h.button("Без оценки")), /Вкус ещё не оценён/);
  assert.match(text(h.button("Неверная старая оценка")), /Вкус ещё не оценён/);
  assert.doesNotMatch(h.html(), /0\/5/); h.unmount();
});

test("Смена фильтра вкуса скрывает прежний результат до эффекта и отсекает поздний ответ", async () => {
  const h = harness("/history?taste=high"); await h.settle(); const previous = h.requests[0];
  h.update({}, "/history?taste=unrated"); assert.doesNotMatch(h.html(), /class="library-card"/); await h.settle();
  assert.equal(previous.init.signal.aborted, true);
  h.requests[1].resolve(result([row(2, "Актуальное блюдо без оценки")])); await h.settle();
  previous.resolve(result([{ ...row(1, "Устаревшее блюдо с оценкой"), taste_score: 5 }])); await h.settle();
  assert.match(h.html(), /Актуальное блюдо без оценки/); assert.doesNotMatch(h.html(), /Устаревшее блюдо с оценкой/); h.unmount();
});

test("БЖУ задаются явно: дробь и ноль доходят до запроса, страниц и возврата", async () => {
  const h = harness("/favorites?page=2&q=рис&taste=high&kcal_max=500"); await h.settle();
  h.requests[0].resolve(result([row(1)], { page: 2, total: 14, pages: 2 })); await h.settle();
  for (const group of ["protein", "fat", "carbs"]) await h.addFilter(group);
  const input = (label) => walk(h.tree).find((node) => node.type === "input" && node.props["aria-label"] === label);
  const changes = [["Белки от, граммов на порцию", "20.05"], ["Жиры до, граммов на порцию", "0"], ["Углеводы до, граммов на порцию", "60"]];
  for (const [label, value] of changes) {
    assert.equal(input(label).props.step, "any");
    input(label).props.onChange({ target: { value } }); await h.settle();
  }
  assert.equal(h.navigations.length, 0); assert.equal(h.requests.length, 1);
  assert.equal(walk(h.tree).filter((node) => ["protein", "fat", "carbs"].includes(node.props["data-filter-type"])).length, 3);
  walk(h.tree).find((node) => node.type === "form").props.onSubmit({ preventDefault() {} });
  const address = h.navigations.at(-1).href, query = new URL(address, "https://smartbite.invalid").searchParams;
  for (const [key, value] of Object.entries({ protein_min: "20.05", fat_max: "0", carbs_max: "60", taste: "high", q: "рис", kcal_max: "500" })) assert.equal(query.get(key), value);
  assert.equal(query.has("page"), false);
  h.update({}, address); await h.settle();
  const current = new URL(h.requests.at(-1).url, "https://smartbite.invalid");
  assert.equal(current.searchParams.get("protein_min"), "20.05"); assert.equal(current.searchParams.get("fat_max"), "0");
  h.requests.at(-1).resolve(result([{ ...row(2), protein_per_serving: 20.1, fat_per_serving: 0, carbs_per_serving: 15 }], { total: 13, pages: 2 })); await h.settle();
  assert.match(text(h.button("Рис из книги")), /Б 20.1 · Ж 0 · У 15 г\/порц./);
  h.button("Рис из книги").props.onClick();
  assert.equal(new URL(h.opened.at(-1)[1], current).searchParams.get("protein_min"), "20.05");
  h.button("Далее").props.onClick(); assert.equal(new URL(h.navigations.at(-1).href, current).searchParams.get("fat_max"), "0");
  h.button("Сбросить").props.onClick(); assert.equal(h.navigations.at(-1).href, "/favorites");
  h.update({}, "/favorites"); await h.settle();
  const reset = new URL(h.requests.at(-1).url, current);
  assert.equal(reset.searchParams.has("protein_min"), false); assert.equal(reset.searchParams.has("fat_max"), false);
  assert.ok(h.requests.every((request) => request.url.startsWith("/api/recipes/page?"))); h.unmount();
});

test("Неполный расчёт с диапазоном БЖУ даёт понятную ошибку, после исправления можно применить фильтр", async () => {
  const h = harness("/history?kcal_state=unknown"); await h.settle();
  h.requests[0].resolve(result([])); await h.settle();
  await h.addFilter("protein");
  const protein = walk(h.tree).find((node) => node.type === "input" && node.props["aria-label"] === "Белки от, граммов на порцию");
  protein.props.onChange({ target: { value: "0" } }); await h.settle();
  const submit = () => walk(h.tree).find((node) => node.type === "form").props.onSubmit({ preventDefault() {} });
  submit(); await h.settle();
  assert.equal(h.navigations.length, 0); assert.match(h.html(), /уберите диапазоны БЖУ/);
  const label = walk(h.tree).find((node) => node.type === "label" && text(node).startsWith("Какие расчёты показывать"));
  walk(label).find((node) => node.type === "select").props.onChange({ target: { value: "complete" } }); await h.settle();
  assert.doesNotMatch(h.html(), /уберите диапазоны БЖУ/); submit();
  const query = new URL(h.navigations.at(-1).href, "https://smartbite.invalid").searchParams;
  assert.equal(query.get("protein_min"), "0"); assert.equal(query.get("kcal_state"), "complete"); h.unmount();
});

test("Смена БЖУ скрывает прежние карточки и игнорирует поздний ответ предыдущего диапазона", async () => {
  const h = harness("/history?protein_min=20"); await h.settle(); const previous = h.requests[0];
  h.update({}, "/history?fat_max=0"); assert.doesNotMatch(h.html(), /class="library-card"/); await h.settle();
  assert.equal(previous.init.signal.aborted, true);
  h.requests[1].resolve(result([{ ...row(2, "Актуальный диапазон"), protein_per_serving: 0, fat_per_serving: 0, carbs_per_serving: 0 }])); await h.settle();
  previous.resolve(result([row(1, "Старый диапазон")])); await h.settle();
  assert.match(h.html(), /Актуальный диапазон/); assert.match(h.html(), /Б 0 · Ж 0 · У 0/);
  assert.doesNotMatch(h.html(), /Старый диапазон/); h.unmount();
});

test("Карточка не выдаёт отсутствующие или повреждённые БЖУ за нулевой расчёт", async () => {
  const h = harness(); await h.settle();
  h.requests[0].resolve(result([row(1, "Старый расчёт"), { ...row(2, "Неполный снимок"), protein_per_serving: 20, fat_per_serving: null, carbs_per_serving: 10 }])); await h.settle();
  assert.doesNotMatch(text(h.button("Старый расчёт")), /г\/порц\./);
  assert.doesNotMatch(text(h.button("Неполный снимок")), /Б 20|г\/порц\./); h.unmount();
});


test("Сортировка применяется явно, сохраняет диапазоны, страницы и возврат, затем сбрасывается", async () => {
  const h = harness("/favorites?page=2&q=рис&taste=high&protein_min=20"); await h.settle();
  h.requests[0].resolve(result([row(1)], { page: 2, total: 14, pages: 2 })); await h.settle();
  await h.openFilters();
  const label = walk(h.tree).find((node) => node.type === "label" && text(node).startsWith("Сортировка"));
  const select = walk(label).find((node) => node.type === "select"); assert.ok(select);
  assert.deepEqual(walk(select).filter((node) => node.type === "option").map((node) => node.props.value),
    ["newest", "oldest", "time_asc", "difficulty_asc", "kcal_asc", "protein_desc"]);
  select.props.onChange({ target: { value: "protein_desc" } }); await h.settle();
  assert.equal(h.navigations.length, 0); assert.equal(h.requests.length, 1);
  walk(h.tree).find((node) => node.type === "form").props.onSubmit({ preventDefault() {} });
  const address = h.navigations.at(-1).href, params = new URL(address, "https://smartbite.invalid").searchParams;
  assert.equal(params.get("sort"), "protein_desc"); assert.equal(params.get("protein_min"), "20");
  assert.equal(params.get("taste"), "high"); assert.equal(params.get("q"), "рис"); assert.equal(params.has("page"), false);
  h.update({}, address); await h.settle();
  assert.equal(new URL(h.requests.at(-1).url, "https://smartbite.invalid").searchParams.get("sort"), "protein_desc");
  h.requests.at(-1).resolve(result([row(2)], { total: 13, pages: 2 })); await h.settle();
  h.button("Рис из книги").props.onClick();
  assert.equal(new URL(h.opened.at(-1)[1], "https://smartbite.invalid").searchParams.get("sort"), "protein_desc");
  h.button("Далее").props.onClick();
  assert.equal(new URL(h.navigations.at(-1).href, "https://smartbite.invalid").searchParams.get("sort"), "protein_desc");
  h.button("Сбросить").props.onClick(); assert.equal(h.navigations.at(-1).href, "/favorites");
  h.update({}, "/favorites"); await h.settle();
  assert.equal(new URL(h.requests.at(-1).url, "https://smartbite.invalid").searchParams.has("sort"), false);
  assert.ok(h.requests.every((request) => request.url.startsWith("/api/recipes/page?"))); h.unmount();
});

test("Смена порядка скрывает старый список и отсекает поздний ответ", async () => {
  const h = harness("/favorites?sort=oldest"); await h.settle(); const previous = h.requests[0];
  h.update({}, "/favorites?sort=time_asc"); assert.doesNotMatch(h.html(), /class="library-card"/); await h.settle();
  assert.equal(previous.init.signal.aborted, true);
  h.requests[1].resolve(result([row(2, "Актуальный порядок")])); await h.settle();
  previous.resolve(result([row(1, "Старый порядок")])); await h.settle();
  assert.match(h.html(), /Актуальный порядок/); assert.doesNotMatch(h.html(), /Старый порядок/);
  assert.equal(walk(h.tree).filter((node) => node.props.className === "library-grid").length, 1); h.unmount();
});

test("Избранное показывает один список и отдельную ссылку на идеи даже без фильтров", async () => {
  const h = harness("/favorites");
  await h.settle();
  h.requests[0].resolve(result([row(1, "Рецепт только один раз")]));
  await h.settle();
  const lists = walk(h.tree).filter((node) => node.props.className === "library-grid");
  assert.equal(lists.length, 1);
  assert.equal((h.html().match(/Рецепт только один раз/g) || []).length, 1);
  assert.ok(walk(h.tree).some((node) => node.props.href === "/recommendations" && text(node) === "Идеи из книги"));
  assert.equal(h.requests.length, 1);
  h.unmount();
});

test("Фильтры скрыты, добавляются по одному и сохраняют черновик до применения", async () => {
  const h = harness("/history?page=2&difficulty_min=2&time_max=30");
  const groups = () => walk(h.tree).filter((node) => node.props["data-filter-type"]).map((node) => node.props["data-filter-type"]);
  const toggle = () => walk(h.tree).find((node) => node.props.id === "library-filter-toggle");
  await h.settle();
  assert.equal(toggle().props["aria-expanded"], false);
  assert.deepEqual(groups(), []);
  assert.match(h.html(), /Применено:.*Сложность.*Время приготовления/);
  await h.addFilter("taste");
  await h.addFilter("taste");
  assert.deepEqual(groups(), ["difficulty", "time", "taste"]);
  const remove = walk(h.tree).find((node) => node.props["aria-label"] === "Убрать фильтр: Сложность");
  remove.props.onClick(); await h.settle();
  const taste = walk(walk(h.tree).find((node) => node.props["data-filter-type"] === "taste")).find((node) => node.type === "select");
  taste.props.onChange({ target: { value: "high" } }); await h.settle();
  toggle().props.onClick(); await h.settle();
  assert.deepEqual(groups(), []);
  await h.openFilters();
  assert.deepEqual(groups(), ["time", "taste"]);
  assert.equal(h.navigations.length, 0);
  assert.equal(h.requests.length, 1);
  walk(h.tree).find((node) => node.type === "form").props.onSubmit({ preventDefault() {} });
  await h.settle();
  const url = new URL(h.navigations.at(-1).href, "https://smartbite.invalid");
  assert.equal(url.searchParams.get("difficulty_min"), null);
  assert.equal(url.searchParams.get("time_max"), "30");
  assert.equal(url.searchParams.get("taste"), "high");
  assert.equal(url.searchParams.get("page"), null);
  assert.equal(toggle().props["aria-expanded"], false);
  h.unmount();
});

test("Метка применяется через URL и остаётся при открытии и возврате", async () => {
  const h = harness("/history?tag=again");
  await h.settle();
  assert.equal(new URL(h.requests[0].url, "https://smartbite.invalid").searchParams.get("tag"), "again");
  h.requests[0].resolve({ ...result([row(9)]), tags: {"9":["again"]} });
  await h.settle();
  assert.match(h.html(), /Применено:.*Метка/);
  const control = walk(h.tree).find(n => n.props.recipeId === 9 && n.props.title);
  assert.deepEqual(Array.from(control.props.value), ["again"]);
  h.button("Рис из книги").props.onClick();
  assert.equal(filters.libraryReturn(h.opened[0][1]), "/history?tag=again");
  h.button("Сбросить").props.onClick(); await h.settle();
  assert.equal(h.navigations.at(-1).href, "/history");
  h.unmount();
});

test("Изменение меток передаёт исходный набор и снимает только выбранную метку", async () => {
  const slots = [];
  let i, calls = [], refresh = 0;
  const react = {useState(value) {
    const index = i++;
    if (!(index in slots)) slots[index] = value;
    return [slots[index], v => { slots[index] = v; }];
  }, useRef(v) { const j = i++; return slots[j] ??= {current:v}; }, useEffect() {} };
  const Panel = load("RecipeTags.tsx", {react,"./library-filters":filters,"./api":{ api:async (...args) => { calls.push(args); } }}, {AbortController}).default;
  const click = label => {
    i=0;
    const tree = Panel({token:"test",recipeId:9,title:"Омлет",value:["quick","breakfast"],refresh:()=>refresh++});
    return walk(tree).find(n=>n.type==="button" && text(n)===label).props.onClick();
  };
  click("Метки"); click("На скорую руку"); click("Хочу повторить"); click("Сохранить");
  await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0],"/api/recipes/9/tags");
  assert.equal(calls[0][1].method,"PUT");
  assert.deepEqual(JSON.parse(calls[0][1].body), {previous:["quick","breakfast"],tags:["breakfast","again"]});
  assert.equal(refresh,1);
});
