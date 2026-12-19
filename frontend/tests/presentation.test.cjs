const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const source = readFileSync(path.join(__dirname, "../app/presentation.ts"), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
const tracker = {};
vm.runInNewContext(compiled, { exports: tracker });

function surface(visible = true) {
  let index = 0, change = () => {};
  const frames = new Map();
  return {
    visible,
    isVisible() { return this.visible; },
    requestFrame(callback) { const id = ++index; frames.set(id, callback); return id; },
    cancelFrame(id) { frames.delete(id); },
    onVisibility(callback) { change = callback; return () => { change = () => {}; }; },
    tick() { const pending = [...frames.values()]; frames.clear(); pending.forEach((callback) => callback()); },
    change(visible) { this.visible = visible; change(); },
  };
}

test("Показ подтверждается один раз после двух видимых кадров", async () => {
  const view = surface(), calls = [];
  tracker.afterVisiblePaint(view, async () => calls.push("sent"));
  view.tick(); await Promise.resolve();
  assert.equal(calls.length, 0);
  view.tick(); await Promise.resolve();
  assert.equal(calls.length, 1);
  view.change(true); view.tick(); view.tick(); await Promise.resolve();
  assert.equal(calls.length, 1);
});
test("Скрытый или ещё не видимый рецепт ждёт появления", async () => {
  const view = surface(false), calls = [];
  tracker.afterVisiblePaint(view, async () => calls.push("sent"));
  view.tick(); view.tick(); await Promise.resolve();
  assert.equal(calls.length, 0);
  view.change(true); view.tick(); view.change(false); view.tick(); await Promise.resolve();
  assert.equal(calls.length, 0);
  view.change(true); view.tick(); view.tick(); await Promise.resolve();
  assert.equal(calls.length, 1);
});
test("Уход со страницы отменяет кадры и ещё не отправленное подтверждение", async () => {
  for (const ticks of [0,1,2]) {
    const view = surface(), calls = [];
    const cancel = tracker.afterVisiblePaint(view, async () => calls.push("sent"));
    for (let i=0;i<ticks;i++) view.tick();
    cancel(); view.tick(); view.tick(); view.change(true); await Promise.resolve();
    assert.equal(calls.length, 0);
  }
});
test("Отказ записи статистики не создаёт повтор или необработанную ошибку", async () => {
  const view = surface();
  let calls = 0;
  tracker.afterVisiblePaint(view, async () => { calls++; throw Error("synthetic"); });
  view.tick(); view.tick(); await Promise.resolve(); await Promise.resolve();
  view.change(true); view.tick(); view.tick(); await Promise.resolve();
  assert.equal(calls, 1);
});
