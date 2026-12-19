const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const source = readFileSync(path.join(__dirname, "../app/ProfilePage.tsx"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
const profile = {};
vm.runInNewContext(compiled, { exports: profile, require: (name) => {
  if (name === "react" || name === "react/jsx-runtime") return require(name);
  throw new Error("Неожиданный импорт: " + name);
} });

test("В публичном профиле и начальных данных больше нет переключателя статистики", () => {
  assert.equal(Object.prototype.hasOwnProperty.call(profile.EMPTY_PROFILE, "collect_statistics"), false);
  const html = renderToStaticMarkup(React.createElement(profile.default, {
    profile: { ...profile.EMPTY_PROFILE, email: "synthetic@example.test" },
    providers: [{ id: "default", name: "Обычный", available: true }], healthContextAvailable: false,
    onSave: async () => {}, onDelete: async () => {}, onLogout() {}, loading: false,
  }));
  assert.doesNotMatch(html, /Участвовать в статистике сервиса/);
  assert.match(html, /Общие отчёты содержат технические счётчики/);
  assert.match(html, /без адресов почты, текстов запросов и отзывов/);
  assert.match(html, /Учитывать мои вкусы/);
  assert.match(html, /Использовать мои оценки для рекомендаций/);
  assert.match(html, /Сохранять историю генераций/);
});

test("Старое значение не отправляется даже из сохранённого объекта, остальные независимые настройки сохраняются", () => {
  const draft = { ...profile.EMPTY_PROFILE, collect_statistics: false, use_preferences: false, learn_from_feedback: false, save_history: false };
  const payload = profile.profileUpdatePayload(draft, { preferences: "рис, томат\nзелень", allergies: "молоко" });
  assert.equal(Object.prototype.hasOwnProperty.call(payload, "collect_statistics"), false);
  assert.equal(payload.use_preferences, false);
  assert.equal(payload.learn_from_feedback, false);
  assert.equal(payload.save_history, false);
  assert.deepEqual(Array.from(payload.preferences), ["рис", "томат", "зелень"]);
  assert.deepEqual(Array.from(payload.allergies), ["молоко"]);
  assert.equal(draft.collect_statistics, false);
});

test("Режим генератора, защитные настройки и явные исключения не подменяются политикой счётчиков", () => {
  const payload = profile.profileUpdatePayload({ ...profile.EMPTY_PROFILE, provider: "qwen", ai_review_enabled: true, share_health_context: false }, {
    exclusions: "рис; молоко", medications: "синтетический препарат", conditions: "синтетическая запись",
  });
  assert.equal(payload.provider, "qwen");
  assert.equal(payload.ai_review_enabled, true);
  assert.equal(payload.share_health_context, false);
  assert.deepEqual(Array.from(payload.exclusions), ["рис", "молоко"]);
  assert.deepEqual(Array.from(payload.medications), ["синтетический препарат"]);
});

test("Скрытые заболевания и препараты сохраняются точно, без очистки и повторного разбора", () => {
  const conditions = ["синтетическая запись, с уточнением"];
  const medications = ["синтетическая запись; не разделять"];
  const draft = { ...profile.EMPTY_PROFILE, conditions, medications,
    use_preferences: false, learn_from_feedback: false, save_history: false };
  const payload = profile.profileUpdatePayload(draft, { preferences: "рис, томат", exclusions: "арахис", allergies: "молоко" }, false);
  assert.deepEqual(Array.from(payload.conditions), conditions);
  assert.deepEqual(Array.from(payload.medications), medications);
  assert.equal(payload.conditions, conditions);
  assert.equal(payload.medications, medications);
  assert.equal(payload.use_preferences, false);
  assert.equal(payload.learn_from_feedback, false);
  assert.equal(payload.save_history, false);
  assert.deepEqual(Array.from(payload.preferences), ["рис", "томат"]);
  assert.deepEqual(Array.from(payload.exclusions), ["арахис"]);
  assert.deepEqual(Array.from(payload.allergies), ["молоко"]);
});

test("Недоступные поля не меняются даже при старых текстах формы, разрешённые можно менять и очищать", () => {
  const draft = { ...profile.EMPTY_PROFILE, conditions: ["прежнее состояние"], medications: ["прежняя запись"] };
  const unavailable = profile.profileUpdatePayload(draft, { conditions: "не применять", medications: "" }, false);
  assert.deepEqual(Array.from(unavailable.conditions), ["прежнее состояние"]);
  assert.deepEqual(Array.from(unavailable.medications), ["прежняя запись"]);
  const available = profile.profileUpdatePayload(draft, { conditions: "новая синтетическая запись", medications: "" }, true);
  assert.deepEqual(Array.from(available.conditions), ["новая синтетическая запись"]);
  assert.deepEqual(Array.from(available.medications), []);
  assert.deepEqual(draft.conditions, ["прежнее состояние"]);
  assert.deepEqual(draft.medications, ["прежняя запись"]);
});

test("Форма передаёт серверную доступность при подготовке обновления профиля", () => {
  assert.match(source, /profileUpdatePayload\(draft, texts, healthContextAvailable\)/);
});
