const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

function load(file, dependencies = {}) {
  const source = ts.transpileModule(readFileSync(path.join(__dirname, "../app", file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const exports = {};
  vm.runInNewContext(source, { exports, URLSearchParams, require: name => dependencies[name] ?? require(name) });
  return exports;
}
const library = load("recipe-library.ts");
const menu = load("week-menu.ts", { "./recipe-library": library });
const book = load("menu-book.ts", { "./week-menu": menu });
const recipe = id => ({ id, title: "Блюдо " + id, is_saved: true, availability: "available",
  ingredients: [{ name: "рис", quantity: "100 г" }] });
function page(number, total, changes = {}) {
  return { page: number, page_size: 50, pages: Math.max(1, Math.ceil(total / 50)), total,
    items: Array.from({ length: Math.max(0, Math.min(50, total - (number - 1) * 50)) },
      (_, index) => recipe((number - 1) * 50 + index + 1)), ...changes };
}
const plain = value => JSON.parse(JSON.stringify(value));

test("Меню загружает все страницы избранного независимо от основного списка", async () => {
  const requests = [], progress = [], controller = new AbortController();
  const result = await book.loadMenuBook(async (address, signal) => {
    const params = new URL(address, "https://smartbite.invalid").searchParams;
    requests.push(params);
    assert.equal(signal, controller.signal);
    const result = page(Number(params.get("page")), 53);
    if (result.page === 1) result.items[0] = { id: 1, availability: "blocked" };
    return result;
  }, controller.signal, "", (scanned, total) => progress.push([scanned, total]));
  assert.equal(result.items.length, 52);
  assert.equal(result.items.at(-1).id, 53);
  assert.equal(result.complete, true);
  assert.equal(result.scanned, 53);
  assert.deepEqual(progress, [[50, 53], [53, 53]]);
  for (const params of requests) {
    assert.equal(params.get("kind"), "saved");
    assert.equal(params.get("sort"), "oldest");
    assert.equal(params.get("page_size"), "50");
    assert.equal(params.has("q"), false);
    assert.equal(params.has("difficulty_min"), false);
  }
});

test("Большая книга ограничена 500 строками и явно остаётся неполной", async () => {
  let calls = 0;
  const result = await book.loadMenuBook(async () => page(++calls, 1200), new AbortController().signal);
  assert.equal(calls, 10);
  assert.equal(result.items.length, 500);
  assert.equal(result.total, 1200);
  assert.equal(result.complete, false);
});

test("Поиск по названию или ингредиенту выполняет сервер и не обрезает слова", async () => {
  const requests = [];
  const result = await book.loadMenuBook(async address => {
    requests.push(new URL(address, "https://smartbite.invalid").searchParams);
    return page(1, 1, { items: [recipe(901)] });
  }, new AbortController().signal, "  греческий йогурт & мёд  ");
  assert.equal(requests[0].get("q"), "греческий йогурт & мёд");
  assert.equal(result.items[0].id, 901);
  await assert.rejects(() => book.loadMenuBook(async () => assert.fail("Лишний HTTP"),
    new AbortController().signal, "я".repeat(101)), /100/);
});

test("Пустая книга, заблокированное и убранное из избранного не становятся вариантами", async () => {
  const signal = new AbortController().signal;
  assert.deepEqual(plain(await book.loadMenuBook(async () => page(1, 0), signal)),
    { items: [], total: 0, scanned: 0, complete: true });
  const result = await book.loadMenuBook(async () => page(1, 3, { items: [
    { id: 1, availability: "check_unavailable" },
    { ...recipe(2), is_saved: false }, recipe(3),
  ] }), signal);
  assert.deepEqual(plain(result.items.map(item => item.id)), [3]);
});

test("Сбой второй страницы не возвращает первую как успешную полную книгу", async () => {
  let calls = 0;
  await assert.rejects(() => book.loadMenuBook(async () => {
    if (++calls === 2) throw Error("Синтетический обрыв сети");
    return page(1, 51);
  }, new AbortController().signal), /обрыв/);
  assert.equal(calls, 2);
});

test("Отмена до и во время HTTP не допускает следующую страницу и поздний прогресс", async () => {
  const before = new AbortController(); before.abort();
  await assert.rejects(() => book.loadMenuBook(async () => assert.fail("Лишний HTTP"), before.signal),
    error => error.name === "AbortError");
  const during = new AbortController(); let calls = 0, progress = 0;
  await assert.rejects(() => book.loadMenuBook(async () => {
    calls++; during.abort(); return page(1, 51);
  }, during.signal, "", () => progress++), error => error.name === "AbortError");
  assert.equal(calls, 1); assert.equal(progress, 0);
});

test("Изменившаяся, повторная или повреждённая страница требует обновления", async () => {
  for (const second of [page(2, 52), page(2, 51, { page: 1 }),
    page(2, 51, { items: [recipe(1)] }), page(2, 51, { items: [] }),
    page(2, 51, { pages: 9 }), page(2, 51, { page_size: 12 })]) {
    let calls = 0;
    await assert.rejects(() => book.loadMenuBook(async () => ++calls === 1 ? page(1, 51) : second,
      new AbortController().signal), /Обновите/);
  }
  for (const raw of [null, {}, page(1, 1, { total: NaN }), page(1, 1, { items: [recipe(-1)] }),
    page(1, 1, { items: [{ ...recipe(1), ingredients: "повреждено" }] }),
    page(1, 1, { items: [{ ...recipe(1), title: null }] }),
    page(1, 1, { items: [{ ...recipe(1), ingredients: [{ name: "рис", quantity: 100 }] }] })]) {
    await assert.rejects(() => book.loadMenuBook(async () => raw, new AbortController().signal), /Обновите/);
  }
});
