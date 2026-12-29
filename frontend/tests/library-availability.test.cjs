const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function load(filename, dependencies = {}) {
  const source = readFileSync(path.join(__dirname, "../app", filename), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const exports = {};
  vm.runInNewContext(compiled, { exports, AbortController, URLSearchParams, Intl,
    setTimeout, clearTimeout, require: (name) => {
      if (Object.hasOwn(dependencies, name)) return dependencies[name];
      if (["react", "react/jsx-runtime"].includes(name)) return require(name);
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  return exports;
}
const library = load("recipe-library.ts");
const filters = load("library-filters.ts");
const context = load("recipe-context.ts");
const walk = (value) => Array.isArray(value) ? value.flatMap(walk)
  : React.isValidElement(value) ? [value, ...walk(value.props.children)] : [];
const text = (value) => value == null || typeof value === "boolean" ? ""
  : Array.isArray(value) ? value.map(text).join("") : React.isValidElement(value) ? text(value.props.children) : String(value);

function harness(target = "card", initialProps = {}) {
  let props = { recipeId: 7, token: "synthetic-owner", availability: "blocked", onRefresh: () => { refreshed++; },
    kind: "history", onOpen: () => { opened++; }, onNew: () => {}, ...initialProps };
  let refreshed = 0, opened = 0, cursor = 0, dirty = true, tree, writes = 0;
  const slots = [], pending = new Map(), requests = [], navigations = [];
  const changed = (a, b) => !a || a.length !== b.length || a.some((value, i) => !Object.is(value, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const index = cursor++;
      if (!slots[index]) slots[index] = { value: typeof initial === "function" ? initial() : initial };
      return [slots[index].value, (value) => {
        const next = typeof value === "function" ? value(slots[index].value) : value;
        if (!Object.is(next, slots[index].value)) { slots[index].value = next; dirty = true; writes++; }
      }];
    },
    useRef(initial) {
      const index = cursor++;
      if (!slots[index]) slots[index] = { value: { current: initial } };
      return slots[index].value;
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
  const module = load("RecipeLibrary.tsx", {
    "./RecipeTags": { default: () => null },
    react: hooks, "./recipe-library": library, "./library-filters": filters, "./recipe-context": context,
    "next/link": { default: (values) => React.createElement("a", values, values.children) },
    "next/navigation": { useRouter: () => ({ replace: (href) => navigations.push(href), push: () => {} }),
      useSearchParams: () => new URLSearchParams(initialProps.search || "") },
    "./BookSuggestions": { default: () => null },
    "./api": { api: (url, init, token) => {
      let resolve, reject;
      const promise = new Promise((done, fail) => { resolve = done; reject = fail; });
      requests.push({ url, init, token, resolve, reject });
      return promise;
    } },
  });
  const component = target === "card" ? module.UnavailableRecipeCard : module.default;
  function render() { cursor = 0; dirty = false; tree = component(props); }
  async function settle() {
    let idle = 0;
    for (let turn = 0; turn < 30; turn++) {
      let work = false;
      if (dirty || !tree) { render(); work = true; }
      if (pending.size) {
        const effects = [...pending.entries()]; pending.clear(); work = true;
        for (const [index, effect] of effects) { slots[index].cleanup?.(); slots[index].cleanup = effect(); }
      }
      await Promise.resolve();
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 3) return;
    }
    assert.fail("Синтетические эффекты не стабилизировались");
  }
  render();
  return { requests, navigations, settle, module,
    get tree() { return tree; }, get refreshed() { return refreshed; }, get opened() { return opened; }, get writes() { return writes; },
    click(label) {
      const button = walk(tree).find((node) => node.type === "button" && text(node.props.children) === label);
      assert.ok(button, "Нет кнопки: " + label);
      return button.props.onClick;
    },
    update(values, effects = true) { props = { ...props, ...values }; dirty = true; if (!effects) render(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
}

test("Библиотека скрывает недоступное содержимое и сохраняет старый совместимый ответ", () => {
  assert.equal(library.libraryAvailability({}), "available");
  assert.equal(library.libraryAvailability({ availability: "available" }), "available");
  assert.equal(library.libraryAvailability({ availability: "blocked" }), "blocked");
  for (const value of ["check_unavailable", "unexpected", null, false]) {
    assert.equal(library.libraryAvailability({ availability: value }), "check_unavailable");
  }
});

for (const availability of ["blocked", "check_unavailable"]) test(`Недоступная карточка (${availability}) не предлагает открыть рецепт`, async () => {
  const h = harness("card", { availability }); await h.settle();
  assert.match(text(h.tree), /состав скрыт/i);
  assert.equal(walk(h.tree).some((node) => node.type === "button" && /открыть рецепт/i.test(text(node.props.children))), false);
  assert.equal(walk(h.tree).find((node) => node.props.href === "/profile").props.href, "/profile");
  assert.equal(h.requests.length, 0);
  h.unmount();
});

test("Подтверждение и отмена не удаляют запись; повторный клик подтверждения даёт один DELETE", async () => {
  const h = harness(); await h.settle();
  h.click("Удалить запись")(); await h.settle();
  assert.match(text(h.tree), /из истории и избранного/);
  assert.match(text(h.tree), /ссылка.*перестанет/);
  h.click("Отмена")(); await h.settle();
  assert.equal(h.requests.length, 0);
  h.click("Удалить запись")(); await h.settle();
  const confirm = h.click("Да, удалить запись");
  const operation = confirm(); const repeated = confirm();
  await h.settle();
  assert.equal(h.requests.length, 1);
  assert.equal(h.requests[0].url, "/api/recipes/7");
  assert.equal(h.requests[0].init.method, "DELETE");
  assert.equal(h.requests[0].token, "synthetic-owner");
  h.requests[0].resolve(undefined); await operation; await repeated; await h.settle();
  assert.equal(h.refreshed, 1); assert.equal(h.opened, 0);
  h.unmount();
});

test("Неизвестный результат удаления требует чтения списка, автоматического повтора нет", async () => {
  const h = harness(); await h.settle(); h.click("Удалить запись")(); await h.settle();
  const operation = h.click("Да, удалить запись")(); await h.settle();
  h.requests[0].reject(new Error("synthetic-sensitive-error")); await operation; await h.settle();
  assert.match(text(h.tree), /не удалось подтвердить удаление/i);
  assert.doesNotMatch(text(h.tree), /synthetic-sensitive/);
  assert.equal(walk(h.tree).filter((node) => node.type === "button" && /Да, удалить/.test(text(node.props.children))).length, 0);
  h.click("Обновить список")(); await h.settle();
  assert.equal(h.refreshed, 1); assert.equal(h.requests.length, 1);
  h.unmount();
});

test("Смена владельца прекращает старый запрос и не обновляет новую библиотеку", async () => {
  const h = harness(); await h.settle(); h.click("Удалить запись")(); await h.settle();
  const oldConfirm = h.click("Да, удалить запись"); const operation = oldConfirm(); await h.settle();
  h.update({ token: "synthetic-other-owner" }); await h.settle();
  assert.equal(h.requests[0].init.signal.aborted, true);
  const writes = h.writes;
  h.requests[0].resolve(); await operation; await h.settle();
  await oldConfirm(); await h.settle();
  assert.equal(h.refreshed, 0); assert.equal(h.requests.length, 1); assert.equal(h.writes, writes);
  h.unmount();
});

test("Старый callback не действует даже в промежутке между render и effect нового владельца", async () => {
  const h = harness(); await h.settle(); h.click("Удалить запись")(); await h.settle();
  const oldConfirm = h.click("Да, удалить запись");
  h.update({ token: "synthetic-other-owner" }, false);
  await oldConfirm(); assert.equal(h.requests.length, 0);
  await h.settle(); h.unmount();
});

test("Закрытие карточки отменяет ожидание без обновления размонтированного интерфейса", async () => {
  const h = harness(); await h.settle(); h.click("Удалить запись")(); await h.settle();
  const operation = h.click("Да, удалить запись")(); await h.settle();
  h.unmount(); const writes = h.writes;
  assert.equal(h.requests[0].init.signal.aborted, true);
  h.requests[0].reject(new Error("late")); await operation;
  assert.equal(h.writes, writes); assert.equal(h.refreshed, 0);
});

test("Настоящий список заменяет недоступную карточку до вывода её названия или состава", async () => {
  const h = harness("library"); await h.settle();
  h.requests[0].resolve({ items: [
    { id: 7, availability: "blocked", title: "Скрытый состав", ingredients: [{ name: "молоко" }], mode: "from_products", is_saved: true },
    { id: 8, title: "Проверенный рис", ingredients: [{ name: "рис" }], mode: "from_products", is_saved: false },
  ], total: 2, pages: 1, page: 1, page_size: 12 });
  await h.settle();
  assert.match(text(h.tree), /Проверенный рис/); assert.doesNotMatch(text(h.tree), /Скрытый состав|молоко/);
  const blocked = walk(h.tree).find((node) => node.type === h.module.UnavailableRecipeCard);
  assert.ok(blocked); assert.equal(blocked.props.recipeId, 7);
  assert.equal(Object.hasOwn(blocked.props, "title"), false); assert.equal(Object.hasOwn(blocked.props, "ingredients"), false);
  blocked.props.onRefresh(); await h.settle();
  assert.equal(h.requests.length, 2); assert.equal(h.opened, 0);
  h.unmount();
});

test("Удаление единственной записи последней страницы сохраняет фильтры и возвращает предыдущую страницу", async () => {
  const h = harness("library", { search: "page=2&q=рис&sort=oldest" }); await h.settle();
  h.requests[0].resolve({ items: [{ id: 7, availability: "check_unavailable" }], total: 13, pages: 2, page: 2, page_size: 12 });
  await h.settle();
  walk(h.tree).find((node) => node.type === h.module.UnavailableRecipeCard).props.onRefresh();
  const target = new URL(h.navigations[0], "https://smartbite.invalid");
  assert.equal(target.pathname, "/history"); assert.equal(target.searchParams.get("q"), "рис");
  assert.equal(target.searchParams.get("sort"), "oldest"); assert.notEqual(target.searchParams.get("page"), "2");
  h.unmount();
});

test("Серверная разметка использует article, ссылку и отдельные нативные кнопки", () => {
  const module = load("RecipeLibrary.tsx", {
    "./RecipeTags": { default: () => null },
    "./recipe-library": library, "./library-filters": filters, "./recipe-context": context,
    "next/link": { default: (values) => React.createElement("a", values, values.children) },
    "next/navigation": {}, "./BookSuggestions": {}, "./api": {},
  });
  const html = renderToStaticMarkup(React.createElement(module.UnavailableRecipeCard, {
    recipeId: 7, token: "synthetic-owner", availability: "blocked", onRefresh: () => {},
  }));
  assert.match(html, /<article/); assert.match(html, /href="\/profile"/); assert.match(html, /type="button"/);
  assert.doesNotMatch(html, /synthetic-owner|100 г|<button[^>]*>.*<button/);
});
