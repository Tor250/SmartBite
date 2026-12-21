const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function loadSource(filename, dependencies = {}) {
  const source = readFileSync(path.join(__dirname, "../app", filename), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(compiled, { exports, require: (name) => {
    if (Object.prototype.hasOwnProperty.call(dependencies, name)) return dependencies[name];
    if (name === "react" || name === "react/jsx-runtime") return require(name);
    throw new Error("Неожиданный импорт: " + name);
  } });
  return exports;
}
const suggestions = loadSource("book-suggestions.ts");
const components = loadSource("BookSuggestions.tsx", {
  "./book-suggestions": suggestions,
  "./api": { api: () => { throw new Error("SSR не должен обращаться к API"); } },
});
const item = (id = 1, title = "Рис с томатом") => ({
  id, title, mode: "from_products", is_saved: true,
  ingredients: [{ name: "рис", quantity: "100 г" }, { name: "томат", quantity: "50 г" }],
  steps: [{ instruction: "Приготовьте рис.", duration_minutes: 20 }],
  preparation_time_minutes: 20, missing_products: [], warning: "Проверка ограничена.", generator: "ai",
});
const response = (values = {}) => ({
  items: [{ recipe: item(), reasons: ["liked", "not_recent"] }],
  personalization_enabled: true, considered: 1, candidate_limit: 200, ...values,
});
const ready = (data = response()) => ({ token: "synthetic-owner", revision: 1, status: "ready", data });
const props = (state, values = {}) => ({
  state, returnTo: "/favorites?page=2&q=рис", onOpen: () => {}, onRefresh: () => {}, ...values,
});
const render = (state, values) => renderToStaticMarkup(React.createElement(components.BookSuggestionsView, props(state, values)));

test("Причины показывают закрытые подписи без пользовательского текста и повторов", () => {
  const labels = suggestions.bookReasonLabels(["liked", "high_taste", "preference_match", "not_recent", "saved", "liked", "__proto__", "<script>"]);
  assert.deepEqual(Array.from(labels), [
    "Вы отметили, что понравилось", "Высокая оценка вкуса", "Совпадает с вашими вкусами",
    "Не повторяет последние подборы", "Из вашей книги",
  ]);
  assert.deepEqual(Array.from(suggestions.bookReasonLabels(["constructor", "unknown"])), ["Из вашей книги"]);
  assert.deepEqual(Array.from(suggestions.bookReasonLabels([])), ["Из вашей книги"]);
});

test("Прежние карточки и ошибки скрываются сразу при смене аккаунта или обновлении", () => {
  const previous = ready();
  assert.equal(suggestions.visibleBookSuggestions(previous, "synthetic-owner", 1), previous);
  for (const state of [previous, { token: "synthetic-owner", revision: 1, status: "error", message: "old" }]) {
    for (const [owner, revision] of [["other-owner", 1], ["synthetic-owner", 2]]) {
      const current = suggestions.visibleBookSuggestions(state, owner, revision);
      assert.equal(current.status, "loading");
      assert.equal(current.data, undefined);
      assert.equal(current.message, undefined);
      assert.doesNotMatch(render(current), /Рис с томатом|old/);
    }
  }
});

test("Загрузка и ошибка локальны; у ошибки есть повтор, старых карточек нет", () => {
  const loading = render({ token: "synthetic", revision: 0, status: "loading" });
  assert.match(loading, /role="status"/);
  assert.match(loading, /Обновить подбор/);
  assert.match(loading, /disabled/);
  assert.doesNotMatch(loading, /class="library-card"/);
  const error = render({ token: "synthetic", revision: 0, status: "error", message: "Обычная книга остаётся доступной." });
  assert.match(error, /role="alert"/);
  assert.match(error, /Повторить/);
  assert.match(error, /Обычная книга остаётся доступной/);
  assert.doesNotMatch(error, /class="library-card"/);
});

test("Подбор объясняет источник, не заявляет приготовление и показывает максимум три карточки", () => {
  const data = response({ items: [1, 2, 3, 4].map((id) => ({ recipe: item(id), reasons: ["not_recent"] })) });
  const html = render(ready(data));
  assert.equal((html.match(/class="library-card"/g) || []).length, 3);
  assert.match(html, /Что приготовить из вашей книги/);
  assert.match(html, /последних 200 сохранённых рецептов/);
  assert.match(html, /Новый рецепт не генерируется/);
  assert.match(html, /Не повторяет последние подборы/);
  assert.doesNotMatch(html, /вы приготовили|вы готовили|уже приготовлено/i);
  assert.match(html, /не является медицинской рекомендацией/);
});

test("Отключённая персонализация обозначена явно, пустая книга отличается от отсутствия подходящих", () => {
  const disabled = render(ready(response({ personalization_enabled: false })));
  assert.match(disabled, /Персонализация отключена: показываем сохранённые рецепты/);
  const cold = render(ready(response({ items: [], considered: 0 })));
  assert.match(cold, /Сохраните первый рецепт/);
  assert.match(cold, /Сохранить в книгу/);
  const blocked = render(ready(response({ items: [], considered: 8 })));
  assert.match(blocked, /Сейчас нет подходящих рецептов/);
  assert.doesNotMatch(blocked, /Сохраните первый рецепт|книга пуста/);
  assert.match(blocked, /href="\/profile"/);
});

test("Названия и ингредиенты экранируются, неизвестная причина не попадает в HTML", () => {
  const recipe = item(1, '<img src=x onerror="alert(1)">');
  recipe.ingredients = [{ name: "<script>alert(2)</script>", quantity: null }];
  const html = render(ready(response({ items: [{ recipe, reasons: ["<script>alert(3)</script>"] }] })));
  assert.match(html, /&lt;img/);
  assert.match(html, /&lt;script&gt;alert\(2\)/);
  assert.doesNotMatch(html, /<img|<script|alert\(3\)/);
  assert.match(html, /Из вашей книги/);
  assert.doesNotMatch(html, /synthetic-owner/);
});

test("Карточка открывает существующий рецепт и передаёт точный адрес возврата", () => {
  const opened = [];
  const returnTo = "/favorites?q=рис&created_to=2026-12-19&timezone=UTC&page=2";
  const recipe = item(7);
  const tree = components.BookSuggestionsView(props(ready(response({ items: [{ recipe, reasons: ["saved"] }] })), {
    returnTo, onOpen: (...args) => opened.push(args),
  }));
  function walk(value) {
    if (Array.isArray(value)) return value.flatMap(walk);
    if (!React.isValidElement(value)) return [];
    return [value, ...walk(value.props.children)];
  }
  const card = walk(tree).find((element) => element.type === "button" && element.props.className === "library-card");
  assert.ok(card);
  card.props.onClick();
  assert.equal(opened.length, 1);
  assert.equal(opened[0][0], recipe);
  assert.equal(opened[0][1], returnTo);
});

test("Поздний ответ или отказ после отмены не меняет подбор", async () => {
  for (const failure of [false, true]) {
    const controller = new AbortController();
    let resolve, reject;
    const pending = new Promise((done, fail) => { resolve = done; reject = fail; });
    const trace = [];
    const task = suggestions.receiveBookSuggestions(() => pending, controller.signal,
      () => trace.push("ready"), () => trace.push("error"));
    controller.abort();
    if (failure) reject(new Error("synthetic")); else resolve(response());
    await task;
    assert.deepEqual(trace, []);
  }
});

test("Завершённый запрос применяет результат, отменённый заранее не запускается", async () => {
  const controller = new AbortController();
  const data = response();
  const received = [], errors = [];
  await suggestions.receiveBookSuggestions(async () => data, controller.signal,
    (value) => received.push(value), (message) => errors.push(message));
  assert.equal(received[0], data);
  await suggestions.receiveBookSuggestions(async () => { throw new Error("raw internal error"); }, controller.signal,
    () => assert.fail("Ошибка не должна давать карточки"), (message) => errors.push(message));
  assert.equal(errors.length, 1);
  assert.match(errors[0], /Обычная книга остаётся доступной|обычная книга остаётся доступной/);
  assert.doesNotMatch(errors[0], /raw internal error/);
  controller.abort();
  await suggestions.receiveBookSuggestions(() => { assert.fail("Отменённый запрос запущен"); }, controller.signal,
    () => assert.fail("Отменённый результат применён"), () => assert.fail("Отменённая ошибка применена"));
});


test("Разнообразие имеет закрытую понятную подпись без повторов и сырого кода", () => {
  assert.deepEqual(Array.from(suggestions.bookReasonLabels(["saved", "variety", "variety", "constructor"])),
    ["Из вашей книги", "Другой состав для разнообразия"]);
  const html = render(ready(response({ items: [{ recipe: item(1), reasons: ["liked", "variety"] }] })));
  assert.match(html, /Вы отметили, что понравилось/);
  assert.match(html, /Другой состав для разнообразия/);
  assert.doesNotMatch(html, /\bvariety\b|constructor/);
});

test("При отсутствии причины интерфейс не выдумывает разнообразие для обычной книги", () => {
  const html = render(ready(response({ personalization_enabled: false,
    items: [{ recipe: item(1), reasons: ["saved"] }] })));
  assert.match(html, /Персонализация отключена/);
  assert.doesNotMatch(html, /Другой состав для разнообразия/);
});

test("Новая идея открывает форму только по нажатию и не запускает API сама", () => {
  let opened = 0;
  const tree = components.BookSuggestionsView(props(ready(), { onIdea: () => { opened++; } }));
  function walk(value) {
    if (Array.isArray(value)) return value.flatMap(walk);
    return React.isValidElement(value) ? [value, ...walk(value.props.children)] : [];
  }
  const button = walk(tree).find((node) => node.type === "button" && node.props.children === "Придумать новый рецепт");
  assert.ok(button); assert.equal(button.props.type, "button"); assert.equal(opened, 0);
  button.props.onClick(); assert.equal(opened, 1);
  const html = render(ready(), { onIdea: () => {} });
  assert.match(html, /Сначала проверьте пожелания/);
  assert.match(html, /При подборе учтём включённые вкусы и оценки/);
});

test("Новая идея доступна без истории, а отключение персонализации объясняется честно", () => {
  const html = render(ready(response({ items: [], considered: 0, personalization_enabled: false })), { onIdea: () => {} });
  assert.match(html, /Придумать новый рецепт/);
  assert.match(html, /Персонализация отключена — можно описать пожелания самостоятельно/);
  assert.doesNotMatch(html, /При подборе учтём включённые вкусы и оценки|Подобрать новый рецепт<\/a>/);
});

test("Ошибка, загрузка и устаревший владелец не показывают действие из старого подбора", () => {
  for (const state of [
    { token: "owner", revision: 0, status: "loading" },
    { token: "owner", revision: 0, status: "error", message: "Ошибка" },
    suggestions.visibleBookSuggestions(ready(), "other", 1),
  ]) assert.doesNotMatch(render(state, { onIdea: () => {} }), /Придумать новый рецепт/);
});

test("Подготовка пожелания сохраняет набранный текст и не дублирует шаблон", () => {
  const context = loadSource("recipe-context.ts");
  for (const value of ["Творог  и йогурт\n\nБез нагрева\n", "  На двоих  ", "д".repeat(1001)]) {
    assert.equal(context.personalRecipeIdeaWishes(value, "", ""), value);
  }
  assert.equal(context.personalRecipeIdeaWishes("", "", ""), context.PERSONAL_RECIPE_IDEA);
  assert.equal(context.personalRecipeIdeaWishes(context.PERSONAL_RECIPE_IDEA, "", ""), context.PERSONAL_RECIPE_IDEA);
  assert.equal(context.personalRecipeIdeaWishes("На двоих", "неострое", "Соус отдельно"), "На двоих\nнеострое\nСоус отдельно");
});
