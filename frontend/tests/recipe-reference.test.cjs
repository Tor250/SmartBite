const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");
function load(file, deps = {}, globals = {}) {
  const js = ts.transpileModule(readFileSync(path.resolve(__dirname, "../app", file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(js, { exports, ...globals, require: name => deps[name] ?? require(name) });
  return exports;
}
const lib = load("recipe-reference.ts");

test("Нормализация текста, исходная ссылка с параметрами не отправляется", () => {
  const x = lib.referenceDraft("На троих", "  [Сырники](https://example.test/123?a=PRIVATE)\r\nТворог  и  яйцо\n\nЖарить.  ", "Запечь");
  assert.match(x.draft,/Сырники\nТворог и яйцо\nЖарить\./);
  assert.match(x.draft,/На троих/);
  assert.match(x.draft,/Запечь/);
  assert.doesNotMatch(x.draft,/example|PRIVATE/);
  assert.equal(x.error,undefined);
});

test("Не импортируем одну ссылку, разметку и пустой текст", () => {
  for (const text of [" ","\n","https://example.test/сырники","<img src=x>рис","1234"]) {
    assert.ok(lib.referenceDraft("",text,"").error);
  }
});

test("Граница проверяется после добавления пожеланий и заголовков, без обрезания", () => {
  const left = 1000 - lib.referenceDraft("Пожелание", "а","").draft.length;
  const exact = lib.referenceDraft("Пожелание", "а".repeat(left + 1),"");
  assert.equal(exact.draft.length,1000);
  assert.equal(exact.error,undefined);
  const larger = lib.referenceDraft("Пожелание", "а".repeat(left + 2),"");
  assert.equal(larger.draft.length,1001);
  assert.match(larger.error,/на 1 симв/);
});
