const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function load(file, dependencies = {}) {
  const source = ts.transpileModule(readFileSync(path.join(__dirname, "../app", file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(source, { exports, AbortController, require: name => dependencies[name] ?? require(name) });
  return exports;
}
const protocol = load("exclusion-preview.ts");
const plain = value => JSON.parse(JSON.stringify(value));
const row = (name = "орехи", also_excludes = ["арахис", "миндаль"]) => ({ name, also_excludes });
const payload = (items = [row()], unknown = []) => ({ schema_version: 1,
  status: unknown.length ? "incomplete" : items.length ? "resolved" : "empty", items, unknown,
  total_excluded: new Set(items.flatMap(item => [item.name, ...item.also_excludes])).size });
class ApiError extends Error { constructor(message, status) { super(message); this.status = status; } }

test("Протокол копирует только поля разбора, сохраняет частичный результат и пустой список", () => {
  const input = payload([row()], ["непонятный пункт"]);
  input.email = "PRIVATE_SYNTHETIC_EMAIL"; input.items[0].profile = "PRIVATE_PROFILE";
  const result = protocol.readExclusionPreview(input);
  assert.deepEqual(Object.keys(result), ["schema_version", "status", "items", "unknown", "total_excluded"]);
  assert.equal(result.status, "incomplete"); assert.equal(result.total_excluded, 3);
  assert.equal(JSON.stringify(result).includes("PRIVATE_"), false);
  result.items[0].also_excludes.push("Локальная правка"); assert.equal(input.items[0].also_excludes.length, 2);
  assert.equal(protocol.readExclusionPreview(payload([])).status, "empty");
});

test("Ложная полнота, повреждённые группы и счётчики не становятся успешным разбором", () => {
  const malformed = [null, {}, { ...payload(), schema_version: 2 }, { ...payload(), status: "empty" },
    { ...payload(), total_excluded: "3" }, { ...payload(), total_excluded: 2 },
    payload([row("орехи", ["орехи"])]), payload([row("орехи", ["арахис", "арахис"])]),
    payload([row(), row()]), payload([], [""]), { ...payload([], ["неизвестно"]), status: "resolved" }];
  for (const value of malformed) assert.throws(() => protocol.readExclusionPreview(value));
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

// Настоящие hooks и обработчики; HTTP, props и жизненный цикл синтетические.
function harness(initial = {}) {
  const slots = [], pending = new Map(), requests = [];
  let props = { values: Object.freeze(["орехи"]), scope: "PRIVATE_OWNER_A", disabled: false, ...initial };
  let cursor = 0, dirty = true, tree;
  const changed = (a, b) => !a || a.length !== b.length || a.some((value, i) => !Object.is(value, b[i]));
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
  const Component = load("ExclusionPreview.tsx", { react: hooks, "./exclusion-preview": protocol,
    "./api": { ApiError, api: (url, init, token) => new Promise((resolve, reject) => requests.push({ url, init, token, resolve, reject })) },
  }).default;
  function render() { cursor = 0; dirty = false; tree = Component(props); }
  async function settle() {
    for (let turn = 0, idle = 0; turn < 45; turn++) {
      let work = false;
      if (dirty || !tree) { render(); work = true; }
      if (pending.size) {
        const effects = [...pending]; pending.clear(); work = true;
        for (const [i, effect] of effects) { slots[i].cleanup?.(); slots[i].cleanup = effect(); }
      }
      await new Promise(resolve => setImmediate(resolve));
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 5) return;
    }
    assert.fail("Эффекты разбора не стабилизировались");
  }
  const button = label => {
    const node = walk(tree).find(n => n.type === "button" && text(n) === label);
    assert.ok(node, "Нет кнопки: " + label); return node;
  };
  return { requests, settle, button, html: () => renderToStaticMarkup(tree),
    nodes: type => walk(tree).filter(node => node.type === type),
    update(changes) { props = { ...props, ...changes }; render(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
}
const BEGIN = "Показать разбор исключений", UPDATE = "Обновить разбор", HIDE = "Скрыть разбор";

test("Разбор начинается только по кнопке, два быстрых нажатия дают один POST без аккаунта", async () => {
  const h = harness(); await h.settle(); assert.equal(h.requests.length, 0);
  const begin = h.button(BEGIN).props.onClick; begin(); begin(); await h.settle();
  assert.equal(h.requests.length, 1);
  const request = h.requests[0]; assert.equal(request.url, "/api/v1/food-exclusions/preview");
  assert.equal(request.init.method, "POST"); assert.equal(request.token, undefined);
  assert.deepEqual(JSON.parse(request.init.body), { exclusions: ["орехи"] });
  assert.equal(request.init.body.includes("PRIVATE_OWNER"), false);
  request.resolve(payload()); await h.settle();
  assert.match(h.html(), /Также исключаются: арахис, миндаль/);
  assert.doesNotMatch(h.html(), /PRIVATE_OWNER/); h.unmount();
});

test("Редактирование скрывает старый ответ сразу и не отправляет ввод до следующей кнопки", async () => {
  const h = harness(); await h.settle(); h.button(BEGIN).props.onClick(); await h.settle();
  const old = h.requests[0]; old.resolve(payload()); await h.settle();
  h.update({ values: ["миндаль и кешью"] });
  assert.doesNotMatch(h.html(), /Также исключаются: арахис/);
  await h.settle(); assert.equal(old.init.signal.aborted, true); assert.equal(h.requests.length, 1);
  assert.match(h.html(), /Исключения изменились/);
  h.button(UPDATE).props.onClick(); await h.settle();
  h.requests[1].resolve(payload([row("миндаль", []), row("кешью", [])])); await h.settle();
  assert.match(h.html(), /Распознано названий: 2/); assert.doesNotMatch(h.html(), /арахис/); h.unmount();
});

test("Частичный разбор показывает неизвестную часть, не подменяя её похожим названием", async () => {
  const values = Object.freeze(["миндаль", "PRIVATE_UNKNOWN"]);
  const h = harness({ values }); await h.settle(); h.button(BEGIN).props.onClick(); await h.settle();
  h.requests[0].resolve(payload([row("миндаль", [])], ["PRIVATE_UNKNOWN"])); await h.settle();
  assert.match(h.html(), /Разбор неполный/); assert.match(h.html(), /PRIVATE_UNKNOWN/);
  assert.match(h.html(), /Распознано названий: 1/);
  assert.deepEqual(values, ["миндаль", "PRIVATE_UNKNOWN"]); h.unmount();
});

test("Возврат к прежнему вводу и смена владельца не возобновляют старый запрос", async () => {
  const h = harness(); await h.settle(); h.button(BEGIN).props.onClick(); await h.settle(); const old = h.requests[0];
  h.update({ values: ["молоко"] }); await h.settle();
  h.update({ values: ["орехи"] }); await h.settle();
  assert.equal(h.requests.length, 1); assert.equal(old.init.signal.aborted, true);
  old.resolve(payload()); await h.settle(); assert.doesNotMatch(h.html(), /Также исключаются/);
  h.button(UPDATE).props.onClick(); await h.settle();
  h.update({ scope: "PRIVATE_OWNER_B" }); assert.doesNotMatch(h.html(), /Также исключаются/); await h.settle();
  assert.equal(h.requests[1].init.signal.aborted, true); assert.equal(h.requests.length, 2); h.unmount();
});

test("Закрытие и повторное открытие того же ввода защищены от старого finally", async () => {
  const h = harness(); await h.settle(); h.button(BEGIN).props.onClick(); await h.settle(); const old = h.requests[0];
  h.button(HIDE).props.onClick(); await h.settle(); h.button(BEGIN).props.onClick(); await h.settle();
  old.resolve(payload()); await h.settle();
  assert.equal(old.init.signal.aborted, true);
  h.button("Разбираем исключения…").props.onClick(); await h.settle();
  assert.equal(h.requests.length, 2);
  h.requests[1].resolve(payload()); await h.settle(); assert.match(h.html(), /Распознано названий: 1/); h.unmount();
});

test("Скрытая панель отменяет HTTP; повторное раскрытие требует новой команды", async () => {
  const h = harness(); await h.settle(); h.button(BEGIN).props.onClick(); await h.settle();
  h.update({ disabled: true }); await h.settle(); assert.equal(h.requests[0].init.signal.aborted, true);
  h.requests[0].resolve(payload()); await h.settle(); assert.doesNotMatch(h.html(), /Также исключаются/);
  h.update({ disabled: false }); await h.settle(); assert.equal(h.requests.length, 1); h.unmount();
});

for (const malformed of [false, true]) test(malformed ? "Повреждённый ответ не выглядит пустым списком" : "Сбой допускает явный повтор без потери ввода", async () => {
  const h = harness(); await h.settle(); h.button(BEGIN).props.onClick(); await h.settle();
  if (malformed) h.requests[0].resolve({ ...payload(), total_excluded: 0 }); else h.requests[0].reject(Error("synthetic network failure"));
  await h.settle(); assert.match(h.html(), /Разбор временно недоступен/); assert.doesNotMatch(h.html(), /не указаны/);
  h.button(UPDATE).props.onClick(); await h.settle(); assert.equal(h.requests.length, 2);
  h.requests[1].resolve(payload([])); await h.settle(); assert.match(h.html(), /исключения не указаны/); h.unmount();
});

test("Большие результаты раскрываются порциями, HTML-подобные строки остаются текстом", async () => {
  const h = harness(); await h.settle(); h.button(BEGIN).props.onClick(); await h.settle();
  const items = Array.from({ length: 15 }, (_, i) => row("Название " + i, []));
  const unknown = Array.from({ length: 13 }, (_, i) => "Неизвестно " + i); unknown[0] = '<img src=x onerror="synthetic">';
  h.requests[0].resolve(payload(items, unknown)); await h.settle();
  assert.equal(h.nodes("details").length, 12); assert.equal(h.nodes("li").length, 12);
  assert.match(h.html(), /&lt;img/); assert.doesNotMatch(h.html(), /<img|<script/);
  h.button("Показать ещё распознанные названия").props.onClick();
  h.button("Показать ещё нераспознанные пункты").props.onClick(); await h.settle();
  assert.equal(h.nodes("details").length, 15); assert.equal(h.nodes("li").length, 13); assert.equal(h.requests.length, 1); h.unmount();
});

test("Профиль передаёт в разбор только пищевые пункты и не сохраняется от просмотра", () => {
  const seen = []; let writes = 0;
  const Preview = props => { seen.push(props); return null; };
  const profileModule = load("ProfilePage.tsx", { "./ExclusionPreview": { default: Preview } });
  const profile = { ...profileModule.EMPTY_PROFILE, email: "synthetic@example.test", exclusions: ["молоко,"], allergies: ["орехи"],
    conditions: ["PRIVATE_CONDITION"], medications: ["PRIVATE_MEDICATION"], preferences: ["PRIVATE_TASTE"] };
  renderToStaticMarkup(React.createElement(profileModule.default, { profile, providers: [], healthContextAvailable: false,
    onSave: async () => writes++, onDelete: async () => writes++, onLogout() {}, loading: false }));
  assert.deepEqual(plain(seen[0].values), ["молоко,", "орехи"]);
  assert.equal(seen[0].disabled, false); assert.equal(writes, 0);
  const restrictions = load("RequestRestrictions.tsx", { "./ExclusionPreview": { default: Preview } }).default;
  renderToStaticMarkup(React.createElement(restrictions, { value: "миндаль,", previewValues: ["орехи", "миндаль"],
    scope: "owner", active: false, onChange: () => writes++ }));
  assert.deepEqual(plain(seen[1].values), ["орехи", "миндаль"]); assert.equal(seen[1].disabled, true); assert.equal(writes, 0);
});
