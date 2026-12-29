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
const clock = load("step-clock.ts");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

test("переключение вкладок не удлиняет таймер и не даёт отрицательного остатка", () => {
  const timer = clock.start(2, 65, 700);
  assert.equal(clock.stamp(clock.remaining(timer, 701)), "01:05");
  assert.equal(clock.remaining(timer, 62700), 3);
  assert.equal(clock.remaining(timer, 65700), 0);
  assert.equal(clock.remaining(timer, 90000), 0);
  assert.equal(clock.toggle(timer, 70000), timer);
});

test("пауза и продолжение сохраняют номер шага и оставшееся время", () => {
  const pause = clock.toggle(clock.start(1, 120, 0), 30000);
  assert.equal(clock.remaining(pause, 200000), 90);
  const resumed = clock.toggle(pause, 200000);
  assert.equal(resumed.step, 1);
  assert.equal(clock.remaining(resumed, 240000), 50);
});

test("таймер доступен по длительности шага, но не по цифрам в тексте", () => {
  for (const duration_minutes of [null, 0, -4, NaN, Infinity, undefined]) {
    assert.equal(clock.seconds({ duration_minutes, instruction: "Нарезать 15 кусочков" }), 0);
  }
  assert.equal(clock.stamp(clock.seconds({ duration_minutes: 90 })), "90:00");
});

test("при первом показе доступна кнопка; пустой список шагов не открывает режим", () => {
  const Mode = load("CookingMode.tsx", { "./step-clock": clock }).default;
  const markup = steps => renderToStaticMarkup(React.createElement(Mode, { title: "Суп", steps }));
  assert.equal(markup([]), "");
  const body = markup([{ instruction: "Варить", duration_minutes: 12 }]);
  assert.match(body, /aria-haspopup="dialog"[^>]*>У плиты/);
  assert.doesNotMatch(body, /Варить|Запустить таймер/);
});
