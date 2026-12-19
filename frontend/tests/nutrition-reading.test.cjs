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
  vm.runInNewContext(compiled, { exports, URL, Intl, require: (name) => {
    if (Object.prototype.hasOwnProperty.call(dependencies, name)) return dependencies[name];
    if (name === "react/jsx-runtime" || name === "react") return require(name);
    throw new Error("Неожиданный импорт: " + name);
  }, fetch: () => { throw new Error("Справочные карточки не должны обращаться к сети"); } });
  return exports;
}
const data = load("nutrition-reading.ts");
const Component = load("NutritionReading.tsx", { "./nutrition-reading": data }).default;
const render = (props = {}) => renderToStaticMarkup(React.createElement(Component, props));
const first = data.NUTRITION_ARTICLES[0];
const source = data.READING_SOURCES[0];

test("Каждая опубликованная карточка имеет проверенный источник и дату либо версию", () => {
  const articles = data.publishedNutritionArticles();
  assert.equal(articles.length, 3);
  assert.equal(new Set(articles.map((item) => item.id)).size, 3);
  for (const item of articles) {
    assert.ok(item.source.publishedOn || item.source.version);
    assert.equal(item.source.status, "reviewed");
    assert.ok(data.isMaterialDate(item.source.reviewedOn));
  }
  assert.match(articles[2].source.version, /2018/);
});

test("Материал без ссылки, даты или проверенного источника не публикуется", () => {
  for (const patch of [
    { url: "" }, { publisher: "" }, { title: "" }, { status: "draft" },
    { publishedOn: undefined, version: undefined }, { reviewedOn: "" },
    { publishedOn: "2026-02-30" }, { reviewedOn: "2026-13-01" },
    { publishedOn: "2027-01-01" }, { version: "" },
  ]) {
    assert.equal(data.publishedNutritionArticles([first], [{ ...source, ...patch }]).length, 0);
    assert.equal(render({ articles: [first], sources: [{ ...source, ...patch }] }), "");
  }
  assert.equal(render({ articles: [{ ...first, sourceId: "missing" }] }), "");
});

test("Опасная или посторонняя ссылка не появляется в карточке", () => {
  for (const url of [
    "javascript:alert(1)", "http://www.who.int/page", "https://www.who.int.example.org/page",
    "https://user:pass@www.who.int/page", "https://www.who.int/page?token=synthetic",
    "https://www.who.int/page#synthetic", "https://example.org/page",
  ]) {
    assert.equal(render({ articles: [first], sources: [{ ...source, url }] }), "");
  }
});

test("Повреждённая карточка и неоднозначный источник скрываются", () => {
  for (const patch of [
    { id: "" }, { id: "<script>" }, { title: "" }, { audience: "" },
    { paragraphs: [] }, { paragraphs: [""] }, { sourceId: "missing" },
  ]) {
    assert.equal(render({ articles: [{ ...first, ...patch }] }), "");
  }
  assert.equal(data.publishedNutritionArticles([first, first]).length, 1);
  assert.equal(data.publishedNutritionArticles([first], [source, source]).length, 0);
  assert.equal(render({ articles: [], sources: [] }), "");
});

test("SSR показывает даты, источники и оговорку в каждой карточке без сети", () => {
  const html = render();
  assert.equal((html.match(/<article\b/g) || []).length, 3);
  assert.equal((html.match(/Не является назначением лечения или индивидуальной диетой/g) || []).length, 3);
  assert.equal((html.match(/rel="noopener noreferrer"/g) || []).length, 3);
  assert.match(html, /id="nutrition-reading"/);
  assert.match(html, /dateTime="2025-08-17"/i);
  assert.match(html, /dateTime="2026-05-11"/i);
  assert.match(html, /SR Legacy, апрель 2018/);
  assert.match(html, /Сверено с источником/);
  assert.match(html, /не суммарный натрий/);
});

test("Текст отображается как текст, а дата форматируется в UTC", () => {
  const html = render({ articles: [{ ...first, title: "<img src=x onerror=alert(1)>", paragraphs: ["<script>synthetic</script>"] }] });
  assert.doesNotMatch(html, /<img|<script/);
  assert.match(html, /&lt;img/);
  assert.match(html, /&lt;script/);
  assert.equal(data.materialDateLabel("2026-05-11").includes("11 мая 2026"), true);
  assert.equal(data.materialDateLabel("2026-02-30"), "");
});
