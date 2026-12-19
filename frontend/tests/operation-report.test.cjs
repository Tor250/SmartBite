const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const source = readFileSync(path.join(__dirname, "../app/operation-report.ts"), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
const report = {};
vm.runInNewContext(compiled, { exports: report, URLSearchParams, Intl });

test("Отчёт передаёт пояс и обе включительные даты только для своего периода", () => {
  const custom = new URLSearchParams(report.operationsQuery("custom", " Europe/Moscow ", "2026-12-01", "2026-12-18"));
  assert.equal(custom.get("timezone"), "Europe/Moscow");
  assert.equal(custom.get("start"), "2026-12-01");
  assert.equal(custom.get("end"), "2026-12-18");
  const preset = new URLSearchParams(report.operationsQuery("7d", "UTC", "2026-01-01", "2026-12-18"));
  assert.equal(preset.has("start"), false);
  assert.equal(preset.has("end"), false);
});
test("Ошибка дат и отсутствие пояса требуют исправить ввод", () => {
  assert.throws(() => report.operationsQuery("today", ""));
  assert.throws(() => report.operationsQuery("custom", "UTC", "", "2026-12-18"));
  assert.throws(() => report.operationsQuery("custom", "UTC", "2026-12-19", "2026-12-18"));
});
test("Нулевой известный расход отличается от неизвестного и пустой доли успеха", () => {
  assert.equal(report.formatMetric(0), "0");
  assert.equal(report.formatMetric(null), "нет данных");
  assert.equal(report.formatMetric(undefined), "нет данных");
});

test("Неизвестный диапазон не становится полным диапазоном или нулевой сложностью", () => {
  assert.equal(report.requestedRangeLabel(null, null), "Не указана / не была записана");
  assert.equal(report.requestedRangeLabel(1, 5), "1–5 из 5");
  assert.equal(report.requestedRangeLabel(2, 2), "2 из 5");
});
