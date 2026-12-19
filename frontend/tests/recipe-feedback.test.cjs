const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const source = readFileSync(path.join(__dirname, "../app/RecipeFeedback.tsx"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
}).outputText;

function load({ callbacks = false } = {}) {
  const exports = {};
  vm.runInNewContext(compiled, { exports, require: (name) => {
    if (name === "react") return callbacks ? { ...React, useId: () => ":synthetic-feedback:" } : React;
    if (name === "react/jsx-runtime") return require(name);
    throw new Error("Неожиданный импорт: " + name);
  } });
  return exports;
}
const moduleExports = load();
const Component = moduleExports.default;
const Controlled = load({ callbacks: true }).default;

function values(changes = {}) {
  return { liked: null, suitable: null, tasteScore: null, clarityScore: null, review: "", ...changes };
}
function props(changes = {}) {
  return {
    values: values(), onChange() {}, onSave() {}, onSignIn() {},
    authenticated: true, persistent: true, busy: false, saved: false, ...changes,
  };
}
function render(changes = {}) {
  return renderToStaticMarkup(React.createElement(Component, props(changes)));
}
function nodes(node) {
  if (Array.isArray(node)) return node.flatMap(nodes);
  if (!React.isValidElement(node)) return [];
  return [node, ...nodes(node.props.children)];
}
function text(node) {
  if (Array.isArray(node)) return node.map(text).join("");
  if (React.isValidElement(node)) return text(node.props.children);
  return node === null || node === undefined || typeof node === "boolean" ? "" : String(node);
}
function tree(changes = {}) {
  return nodes(Controlled(props(changes)));
}
function byLabel(list, label) {
  const result = list.find((node) => node.props["aria-label"] === label);
  assert.ok(result, "Не найдена кнопка " + label);
  return result;
}
function saveButton(list) {
  return list.find((node) => node.type === "button" && /Сохранить отзыв|Отзыв сохранён|Подождите/.test(text(node)));
}
function score(list, name) {
  const result = list.find((node) => node.type === "select" && node.props.id.endsWith("-" + name));
  assert.ok(result, "Не найдена шкала " + name);
  return result;
}
function normalized(value) {
  return JSON.parse(JSON.stringify(value));
}

test("SSR объясняет шкалы, время оценки, медицинскую границу и полезный комментарий", () => {
  const html = render();
  assert.match(html, /Вкус после приготовления/);
  assert.match(html, /1 — Совсем не понравилось/);
  assert.match(html, /5 — Очень понравилось/);
  assert.match(html, /1 — Непонятно/);
  assert.match(html, /5 — Всё понятно/);
  assert.match(html, /Можно оценить по тексту, до приготовления/);
  assert.match(html, /Медицинскую безопасность эта отметка не подтверждает/);
  assert.match(html, /времени, порциях, заменах продуктов или непонятном шаге/);
  assert.match(html, /maxlength="1000"/i);
  assert.match(html, /0\/1000/);
  assert.doesNotMatch(html, /помогает улучшать подбор|обуч|всегда учт|автоматически улуч/i);
});

test("Настоящий SSR useId даёт разные идентификаторы двум экземплярам", () => {
  const html = renderToStaticMarkup(React.createElement("div", null,
    React.createElement(Component, props()), React.createElement(Component, props())));
  const identifiers = Array.from(html.matchAll(/\sid="([^"]+)"/g), (match) => match[1]);
  assert.ok(identifiers.length > 10);
  assert.equal(new Set(identifiers).size, identifiers.length);
});

test("Все описания, группы, labels и aria-pressed связаны с доступными элементами", () => {
  const list = tree({ values: values({ liked: false, suitable: true }) });
  const ids = new Set(list.map((node) => node.props.id).filter(Boolean));
  for (const node of list) {
    for (const name of ["aria-describedby", "aria-labelledby"]) {
      if (node.props[name]) for (const id of node.props[name].split(" ")) assert.ok(ids.has(id), id);
    }
    if (node.props.htmlFor) assert.ok(ids.has(node.props.htmlFor));
    if (node.type === "button") assert.equal(node.props.type, "button");
  }
  assert.equal(byLabel(list, "Понравилась идея блюда?: Нет").props["aria-pressed"], true);
  assert.equal(byLabel(list, "Понравилась идея блюда?: Да").props["aria-pressed"], false);
  assert.equal(byLabel(list, "Подходит мне: Да").props["aria-pressed"], true);
});

test("Гостю доступен вход, сохранение не показывается и не вызывается", () => {
  let signIns = 0, saves = 0;
  const list = tree({ authenticated: false, values: values({ tasteScore: 5 }),
    onSignIn() { signIns++; }, onSave() { saves++; } });
  assert.equal(saveButton(list), undefined);
  const login = list.find((node) => node.type === "button" && text(node) === "Войти");
  assert.ok(login && !login.props.disabled);
  login.props.onClick();
  assert.equal(signIns, 1);
  assert.equal(saves, 0);
  assert.match(render({ authenticated: false }), /чтобы сохранить оценку и отзыв/);
});

test("Для результата аккаунта без id предлагается сначала сохранить рецепт, без повторного входа", () => {
  const html = render({ authenticated: true, persistent: false });
  assert.match(html, /Сначала сохраните рецепт в книгу/);
  assert.doesNotMatch(html, />Войти<\/button>/);
  assert.equal(saveButton(tree({ authenticated: true, persistent: false,
    values: values({ review: "Есть замечание" }) })), undefined);
});

test("Пустой или пробельный отзыв не отправляется даже при программном вызове onClick", () => {
  for (const review of ["", " \n\t "]) {
    let calls = 0;
    const button = saveButton(tree({ values: values({ review }), onSave() { calls++; } }));
    assert.equal(button.props.disabled, true);
    button.props.onClick();
    assert.equal(calls, 0);
  }
});

test("Любая одна содержательная оценка достаточна, в том числе отрицательный ответ", () => {
  const cases = [{ liked: false }, { suitable: false }, { tasteScore: 1 }, { clarityScore: 5 }, { review: "Неясен шаг 3" }];
  for (const value of cases) {
    let calls = 0;
    const button = saveButton(tree({ values: values(value), onSave() { calls++; } }));
    assert.equal(button.props.disabled, false);
    button.props.onClick();
    assert.equal(calls, 1);
  }
});

test("Binary controls посылают только изменённое поле и умеют вернуть null", () => {
  const changes = [];
  const original = Object.freeze(values({ liked: true, suitable: false, review: "Текст" }));
  const list = tree({ values: original, onChange(patch) { changes.push(normalized(patch)); } });
  byLabel(list, "Понравилась идея блюда?: Нет").props.onClick();
  byLabel(list, "Понравилась идея блюда?: Не оценивать").props.onClick();
  byLabel(list, "Подходит мне: Да").props.onClick();
  byLabel(list, "Подходит мне: Не оценивать").props.onClick();
  assert.deepEqual(changes, [{ liked: false }, { liked: null }, { suitable: true }, { suitable: null }]);
  assert.equal(original.liked, true);
  assert.equal(original.suitable, false);
  assert.equal(original.review, "Текст");
});

test("Шкалы принимают 1–5 и явный null, сохраняя controlled значения независимыми", () => {
  const changes = [];
  const original = values({ tasteScore: 2, clarityScore: 4 });
  const list = tree({ values: original, onChange(patch) { changes.push(normalized(patch)); } });
  assert.equal(score(list, "tasteScore").props.value, 2);
  assert.equal(score(list, "clarityScore").props.value, 4);
  for (const number of [1, 2, 3, 4, 5]) {
    score(list, "tasteScore").props.onChange({ target: { value: String(number) } });
  }
  score(list, "tasteScore").props.onChange({ target: { value: "" } });
  score(list, "clarityScore").props.onChange({ target: { value: "1" } });
  assert.deepEqual(changes, [
    { tasteScore: 1 }, { tasteScore: 2 }, { tasteScore: 3 }, { tasteScore: 4 },
    { tasteScore: 5 }, { tasteScore: null }, { clarityScore: 1 },
  ]);
  assert.equal(original.tasteScore, 2);
  assert.equal(original.clarityScore, 4);
});

test("Шкалы не пропускают значения вне API-контракта", () => {
  const changes = [];
  const list = tree({ onChange(patch) { changes.push(patch); } });
  for (const raw of ["0", "6", "2.5", "NaN", "ошибка"]) {
    score(list, "tasteScore").props.onChange({ target: { value: raw } });
  }
  assert.deepEqual(changes, []);
  for (const tasteScore of [0, 6, 2.5, NaN]) {
    let saves = 0;
    const button = saveButton(tree({ values: values({ tasteScore }), onSave() { saves++; } }));
    assert.equal(button.props.disabled, true);
    button.props.onClick();
    assert.equal(saves, 0);
  }
});

test("Комментарий controlled, ограничен текущим backend-пределом и показывает счётчик", () => {
  const changes = [];
  const list = tree({ values: values({ review: "Замена" }), onChange(patch) { changes.push(normalized(patch)); } });
  const textarea = list.find((node) => node.type === "textarea");
  assert.equal(textarea.props.value, "Замена");
  assert.equal(textarea.props.maxLength, 1000);
  textarea.props.onChange({ target: { value: "Две порции, рис готовился 20 минут" } });
  assert.deepEqual(changes, [{ review: "Две порции, рис готовился 20 минут" }]);
  assert.match(render({ values: values({ review: "Замена" }) }), /6\/1000/);
  assert.equal(saveButton(tree({ values: values({ review: "x".repeat(1000) }) })).props.disabled, false);
  let saves = 0;
  const oversized = saveButton(tree({ values: values({ review: "x".repeat(1001) }), onSave() { saves++; } }));
  assert.equal(oversized.props.disabled, true);
  oversized.props.onClick();
  assert.equal(saves, 0);
});

test("Текст отзыва экранируется в SSR, а не становится разметкой", () => {
  const html = render({ values: values({ review: '<script>alert("synthetic")</script>' }) });
  assert.match(html, /&lt;script&gt;/);
  assert.doesNotMatch(html, /<script>/);
});

test("Busy блокирует все controls и callback даже при искусственном вызове событий", () => {
  for (const authenticated of [true, false]) {
    const changes = [], saves = [], logins = [];
    const list = tree({ authenticated, busy: true, values: values({ review: "Есть отзыв" }),
      onChange(patch) { changes.push(patch); }, onSave() { saves.push(true); }, onSignIn() { logins.push(true); } });
    for (const node of list.filter((node) => ["button", "input", "select", "textarea"].includes(node.type))) {
      assert.equal(node.props.disabled, true, String(node.type));
      if (node.props.onClick) node.props.onClick();
      if (node.props.onChange) node.props.onChange({ target: { value: node.type === "select" ? "5" : "Замена" } });
    }
    assert.deepEqual(changes, []);
    assert.deepEqual(saves, []);
    assert.deepEqual(logins, []);
    assert.equal(list[0].props["aria-busy"], true);
  }
});

test("Сохранённый отзыв показывает статус, не отправляется повторно и позволяет редактировать", () => {
  let saves = 0;
  const patches = [];
  const list = tree({ saved: true, values: values({ tasteScore: 4 }),
    onSave() { saves++; }, onChange(patch) { patches.push(normalized(patch)); } });
  const button = saveButton(list);
  assert.equal(button.props.disabled, true);
  assert.equal(text(button), "Отзыв сохранён ✓");
  button.props.onClick();
  assert.equal(saves, 0);
  assert.ok(list.some((node) => node.props.role === "status" && /Любой пункт можно изменить/.test(text(node))));
  assert.equal(score(list, "tasteScore").props.disabled, false);
  score(list, "tasteScore").props.onChange({ target: { value: "5" } });
  assert.deepEqual(patches, [{ tasteScore: 5 }]);
});

test("Синтетический путь: прочитал, оценил понятность, приготовил, дополнил отзыв и сохранил", () => {
  let current = values(), saved = false;
  const submissions = [];
  const rerender = () => tree({ values: current, saved,
    onChange(patch) { current = { ...current, ...normalized(patch) }; saved = false; },
    onSave() { submissions.push({ ...current }); saved = true; } });
  assert.equal(saveButton(rerender()).props.disabled, true);
  score(rerender(), "clarityScore").props.onChange({ target: { value: "2" } });
  assert.equal(current.tasteScore, null);
  saveButton(rerender()).props.onClick();
  assert.equal(submissions.length, 1);
  assert.equal(submissions[0].clarityScore, 2);
  assert.equal(submissions[0].tasteScore, null);
  assert.equal(saveButton(rerender()).props.disabled, true);
  score(rerender(), "tasteScore").props.onChange({ target: { value: "4" } });
  const textarea = rerender().find((node) => node.type === "textarea");
  textarea.props.onChange({ target: { value: "Риса хватило на две порции; в шаге 2 нужно больше воды." } });
  byLabel(rerender(), "Подходит мне: Да").props.onClick();
  saveButton(rerender()).props.onClick();
  assert.equal(submissions.length, 2);
  assert.equal(submissions[1].tasteScore, 4);
  assert.equal(submissions[1].clarityScore, 2);
  assert.equal(submissions[1].suitable, true);
  assert.match(submissions[1].review, /две порции/);
});

test("У бинарных ответов и шкал null остаётся явным невыбранным значением", () => {
  const list = tree();
  assert.equal(byLabel(list, "Понравилась идея блюда?: Не оценивать").props["aria-pressed"], true);
  assert.equal(byLabel(list, "Подходит мне: Не оценивать").props["aria-pressed"], true);
  assert.equal(score(list, "tasteScore").props.value, "");
  assert.equal(score(list, "clarityScore").props.value, "");
});
