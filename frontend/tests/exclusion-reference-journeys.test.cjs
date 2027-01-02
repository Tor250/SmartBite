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
  const code = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, AbortController,
    require: (name) => {
      if (Object.prototype.hasOwnProperty.call(dependencies, name)) return dependencies[name];
      if (name === "react" || name === "react/jsx-runtime") return require(name);
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  return exports;
}
const reference = load("exclusion-reference.ts");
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
const row = (name, aliases = [name], also_excludes = []) => ({ name, aliases, also_excludes });
const payload = (items = [row("молоко", ["молоко", "молока"], ["йогурт"]), row("йогурт")]) => ({
  schema_version: 1, total: items.length, items,
});

// Выполняются обработчики и эффекты компонента; HTTP и жизненный цикл синтетические.
function harness() {
  const requests = [], slots = [], pending = new Map();
  let cursor = 0, tree, dirty = true, writes = 0;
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
    useEffect(effect, deps) {
      const index = cursor++, slot = slots[index] || (slots[index] = {});
      if (changed(slot.deps, deps)) { slot.deps = deps; pending.set(index, effect); }
    },
  };
  const Component = load("ExclusionReference.tsx", {
    react: hooks, "./exclusion-reference": reference,
    "./api": { api: (url, init, token) => {
      let resolve, reject;
      const promise = new Promise((done, fail) => { resolve = done; reject = fail; });
      requests.push({ url, init, token, resolve, reject });
      return promise;
    } },
  }).default;
  function render() { cursor = 0; dirty = false; tree = Component(); }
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
  return {
    requests, settle, render,
    get tree() { return tree; }, get writes() { return writes; },
    html: () => renderToStaticMarkup(tree),
    outer: () => walk(tree).find((node) => node.type === "details" && node.props.onToggle),
    rows: () => walk(tree).filter((node) => node.type === "details" && node.props.className.includes("profile-card")),
    toggle(open) {
      const target = { open };
      this.outer().props.onToggle({ target, currentTarget: target });
    },
    query(value) {
      const input = walk(tree).find((node) => node.type === "input" && node.props.type === "search");
      assert.ok(input); input.props.onChange({ target: { value } });
    },
    button(label) {
      const found = walk(tree).find((node) => node.type === "button" && text(node).includes(label));
      assert.ok(found, "Нет кнопки: " + label); return found;
    },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
}

test("Список загружается по раскрытию без аккаунта; поиск и просмотр групп не отправляют запросы", async () => {
  const h = harness(); await h.settle();
  assert.equal(h.requests.length, 0); assert.match(h.html(), /ограниченный словарь/);
  h.toggle(true); await h.settle(); assert.match(h.html(), /Загружаем словарь/);
  assert.equal(h.requests.length, 1); assert.equal(h.requests[0].url, "/api/v1/food-exclusions");
  assert.equal(h.requests[0].token, undefined);
  const input = payload(); input.private_profile = "PRIVATE_SYNTHETIC_PROFILE";
  h.requests[0].resolve(input); await h.settle();
  assert.equal(h.rows().length, 2);
  assert.match(h.html(), /Этот запрет также исключает/); assert.doesNotMatch(h.html(), /PRIVATE_SYNTHETIC_PROFILE/);
  const search = walk(h.tree).find((node) => node.type === "input");
  assert.equal(search.props.maxLength, 100);
  assert.equal(search.props["aria-describedby"], "food-exclusions-limits food-exclusions-search-note");
  h.query("МОЛОКА"); await h.settle(); assert.equal(h.rows().length, 1);
  assert.match(h.html(), /Найдено названий: 1/);
  h.query("диабет"); await h.settle(); assert.equal(h.rows().length, 0);
  assert.match(h.html(), /в словаре не найдено/); assert.equal(h.requests.length, 1);
  h.query(""); await h.settle(); assert.equal(h.rows().length, 2); h.unmount();
});

test("Дополнительные результаты открываются кнопкой; вложенное раскрытие не сбрасывает видимую часть", async () => {
  const h = harness(); h.toggle(true); await h.settle();
  const items = Array.from({ length: 15 }, (_, i) => row("Название " + String(i).padStart(2, "0")));
  h.requests[0].resolve(payload(items)); await h.settle(); assert.equal(h.rows().length, 12);
  h.button("Показать ещё").props.onClick(); await h.settle(); assert.equal(h.rows().length, 15);
  h.outer().props.onToggle({ currentTarget: { open: true }, target: { open: true } }); await h.settle();
  assert.equal(h.rows().length, 15);
  h.query("Название 14"); await h.settle(); assert.equal(h.rows().length, 1);
  h.query(""); await h.settle(); assert.equal(h.rows().length, 12); h.unmount();
});

for (const malformed of [false, true]) {
  test((malformed ? "Повреждённый ответ" : "Сбой сети") + " даёт понятный повтор вместо пустого списка", async () => {
    const h = harness(); h.toggle(true); await h.settle();
    if (malformed) h.requests[0].resolve({ schema_version: 999, private: "PRIVATE_SYNTHETIC_ERROR" });
    else h.requests[0].reject(new Error("PRIVATE_SYNTHETIC_ERROR"));
    await h.settle();
    assert.match(h.html(), /role="alert"/); assert.match(h.html(), /недоступность не означает/);
    assert.doesNotMatch(h.html(), /PRIVATE_SYNTHETIC_ERROR|Найдено названий: 0/);
    h.button("Повторить загрузку").props.onClick(); h.render();
    assert.doesNotMatch(h.html(), /role="alert"/); await h.settle();
    assert.equal(h.requests.length, 2); assert.equal(h.requests[0].init.signal.aborted, true);
    h.requests[1].resolve(payload()); await h.settle(); assert.equal(h.rows().length, 2); h.unmount();
  });
}

for (const lateFailure of [false, true]) {
  test("Закрытие и повторное раскрытие отсекают поздний " + (lateFailure ? "отказ" : "ответ"), async () => {
    const h = harness(); h.toggle(true); await h.settle(); const previous = h.requests[0];
    h.toggle(false); await h.settle(); assert.equal(previous.init.signal.aborted, true);
    h.toggle(true); await h.settle(); assert.equal(h.requests.length, 2);
    h.requests[1].resolve(payload([row("Новый список")])); await h.settle();
    if (lateFailure) previous.reject(new Error("Старая ошибка"));
    else previous.resolve(payload([row("Старый список")]));
    await h.settle(); assert.match(h.html(), /Новый список/);
    assert.doesNotMatch(h.html(), /Старый список|Старая ошибка|role="alert"/); h.unmount();
  });
}

test("Размонтирование отменяет чтение и не допускает поздней записи состояния", async () => {
  const h = harness(); h.toggle(true); await h.settle(); const previous = h.requests[0];
  h.unmount(); const before = h.writes; assert.equal(previous.init.signal.aborted, true);
  previous.resolve(payload()); await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
  assert.equal(h.writes, before);
});

test("Помощь содержит настоящий справочник без запроса при SSR", () => {
  const Component = load("ExclusionReference.tsx", { "./exclusion-reference": reference,
    "./api": { api: () => { assert.fail("SSR не должен загружать данные"); } } }).default;
  const Help = load("HelpPage.tsx", { "./QuickGuide": { default: () => null },
    "./NutritionReading": { default: () => null }, "./ExclusionReference": { default: Component } }).default;
  const markup = renderToStaticMarkup(React.createElement(Help));
  assert.match(markup, /id="food-exclusions"/); assert.match(markup, /ограниченный словарь/);
  assert.match(markup, /Посмотреть поддерживаемые названия/);
});

test("Строка, похожая на HTML, остаётся текстом вместо разметки", async () => {
  const h = harness(); h.toggle(true); await h.settle();
  h.requests[0].resolve(payload([row('<img src=x onerror="synthetic">')])); await h.settle();
  assert.match(h.html(), /&lt;img/); assert.doesNotMatch(h.html(), /<img|<script/); h.unmount();
});

test("Форма и профиль открывают словарь отдельно, не вызывая сохранение и не добавляя медицинские поля", () => {
  let writes = 0;
  const preview = { "./ExclusionPreview": { default: () => null } };
  const Restrictions = load("RequestRestrictions.tsx", preview).default;
  const Profile = load("ProfilePage.tsx", preview);
  const markup = renderToStaticMarkup(React.createElement(Restrictions, { value: "лук", onChange: () => writes++ }));
  const profile = renderToStaticMarkup(React.createElement(Profile.default, {
    profile: { ...Profile.EMPTY_PROFILE, email: "synthetic@example.test" }, providers: [], healthContextAvailable: false,
    onSave: async () => { writes++; }, onDelete: async () => { writes++; }, onLogout() {}, loading: false,
  }));
  for (const html of [markup, profile]) {
    assert.match(html, /«Орехи» исключат и арахис/);
    assert.match(html, /«миндаль и кешью»/);
    assert.match(html, /href="\/help#food-exclusions"/); assert.match(html, /target="_blank"/);
    assert.match(html, /rel="noopener noreferrer"/); assert.match(html, /новая вкладка/);
  }
  assert.doesNotMatch(profile, /id="profile-conditions"|id="profile-medications"/);
  assert.equal((profile.match(/type="checkbox"/g) || []).length, 4); assert.equal(writes, 0);
});
