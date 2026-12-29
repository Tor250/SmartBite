const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");

const token = "aB-_".repeat(8);
const sample = {
  title: " Гречка\n  с грибами ", preparation_time_minutes: 25,
  ingredients: [{ name: "гречка", quantity: "1 стакан" }, { name: "грибы", quantity: null }],
  steps: [{ instruction: "Приготовьте крупу.", duration_minutes: null }],
  missing_products: [], warning: "Проверьте состав.",
};

function compile(name) {
  const file = path.join(__dirname, "../app/shared/[token]", name + ".ts");
  return ts.transpileModule(readFileSync(file, "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
}
const data = {};
vm.runInNewContext(compile("public-recipe"), { exports: data });
const code = compile("preview");
function preview(fetch, env = {}) {
  const exports = {};
  vm.runInNewContext(code, {
    exports, fetch, AbortSignal, process: { env },
    require(name) {
      if (name === "./public-recipe") return data;
      if (name === "react") return { cache: fn => fn };
      throw Error("Неожиданный импорт: " + name);
    },
  });
  return exports;
}

test("Адрес API ограничен серверной сетью, запрос не наследует адрес сайта и сессию", async () => {
  for (const [host, expected] of [[undefined, "backend"], ["test-api", "test-api"],
      ["127.0.0.1", "127.0.0.1"], ["example.test/other", "backend"]]) {
    const calls = [];
    const { readSharedRecipe } = preview(async (url, init) => {
      calls.push({ url, init });
      return Response.json(sample);
    }, { SMARTBITE_SHARED_API_HOST: host, NEXT_PUBLIC_API_URL: "https://example.test" });
    assert.equal((await readSharedRecipe(token)).kind, "available");
    assert.equal(calls.length, 1);
    const { url, init } = calls[0];
    assert.equal(url, "http://" + expected + ":8000/api/shared/recipes/" + token);
    assert.equal(init.redirect, "error");
    assert.equal(init.cache, "no-store");
    assert.equal(init.credentials, "omit");
    assert.equal(init.headers, undefined);
    assert.ok(init.signal instanceof AbortSignal);
  }
});

test("Неподходящий формат ссылки не вызывает запрос к API", async () => {
  let count = 0;
  const { readSharedRecipe } = preview(() => { count++; });
  for (const invalid of ["", "../profile", token.slice(1), token + "a", token.slice(1) + "?",
      "a".repeat(30) + "/b", "%2e".repeat(10) + "ab"]) {
    assert.equal((await readSharedRecipe(invalid)).kind, "unavailable");
  }
  assert.equal(count, 0);
});

test("Только публичные поля переходят в HTML; превью содержит название, время и состав", async () => {
  const { readSharedRecipe, previewMetadata } = preview(async () => Response.json({
    ...sample, author_id: "PRIVATE", prompt: "PRIVATE", feedback: "PRIVATE",
    ingredients: sample.ingredients.map(item => ({ ...item, label: "PRIVATE" })),
    steps: sample.steps.map(step => ({ ...step, comment: "PRIVATE" })),
  }));
  const snapshot = await readSharedRecipe(token);
  assert.deepEqual(JSON.parse(JSON.stringify(snapshot.recipe)), sample);
  const meta = previewMetadata(snapshot);
  assert.equal(meta.title, "Гречка с грибами — SmartBite");
  assert.equal(meta.openGraph.title, "Гречка с грибами");
  assert.equal(meta.description, "25 мин · Ингредиенты: гречка, грибы.");
  assert.equal(meta.twitter.title, meta.openGraph.title);
  assert.equal(meta.twitter.description, meta.openGraph.description);
  assert.equal(meta.openGraph.description, meta.description);
  assert.equal(meta.robots.index, false);
  assert.equal(meta.referrer, "no-referrer");
  assert.ok(!JSON.stringify(meta).includes(token));
  assert.doesNotMatch(JSON.stringify(meta), /PRIVATE|Приготовьте крупу/);
});

test("Длинные строки сокращаются только в превью; неизвестное время не становится нулём", () => {
  const recipe = { ...sample, title: "Яблоко ".repeat(50), preparation_time_minutes: null,
    ingredients: [{ name: "слива ".repeat(100), quantity: null }] };
  const meta = preview().previewMetadata({ kind: "available", recipe });
  assert.ok(meta.openGraph.title.length <= 90);
  assert.ok(meta.description.length <= 160);
  assert.match(meta.description, /^Ингредиенты: слива .*…$/);
  assert.equal(recipe.title.length, 350);
});

test("Отзыв и сбой различаются; ошибки и повреждённые записи не становятся превью", async () => {
  for (const [kind, respond] of [
    ["unavailable", () => new Response("PRIVATE", { status: 404 })],
    ["unavailable", () => new Response("PRIVATE", { status: 410 })],
    ["retry", () => new Response("PRIVATE", { status: 503 })],
    ["retry", () => { throw new DOMException("PRIVATE", "TimeoutError"); }],
    ["retry", () => new Response("PRIVATE")],
    ["retry", () => Response.json({ ...sample, ingredients: [{ name: "PRIVATE", quantity: {} }] })],
    ["retry", () => Response.json({ ...sample, steps: [null] })],
    ["retry", () => Response.json({ ...sample, missing_products: [{ name: "PRIVATE" }] })],
  ]) {
    const { readSharedRecipe, previewMetadata } = preview(respond);
    const result = await readSharedRecipe(token);
    assert.equal(result.kind, kind);
    assert.doesNotMatch(JSON.stringify([result, previewMetadata(result)]), /PRIVATE|гречка|Гречка/);
  }
});
