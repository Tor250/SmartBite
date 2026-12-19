const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const source = readFileSync(path.join(__dirname, "../app/ProfilePage.tsx"), "utf8");
const mod = {};
vm.runInNewContext(ts.transpileModule(source, {compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
}}).outputText, {exports: mod, require});
function profileMarkup(available) {
  return renderToStaticMarkup(React.createElement(mod.default, {
    profile: {...mod.EMPTY_PROFILE, email: "synthetic@example.test"},
    providers: [{id:"default",name:"По умолчанию",available:true}],
    healthContextAvailable: available, onSave:async()=>{},onDelete:async()=>{},onLogout(){},loading:false,
  }));
}
test("Профиль явно сообщает об отсутствии медицинского подбора и не обещает фильтра по диагнозу", () => {
  const html=profileMarkup(false);
  assert.match(html,/Подбор лечебного питания по диагнозу и проверка сочетаний еды с лекарствами пока не поддерживаются/);
  assert.match(html,/Заболевания и препараты сохраняются в профиле, но не участвуют в подборе/);
  assert.match(html,/Не указывайте диагнозы и препараты в свободных пожеланиях и вкусах/);
  assert.doesNotMatch(html,/Заполните то, что хотите учитывать/);
  assert.match(html, /disabled=""[^>]*\/><span><strong>Передавать сведения о здоровье/);
});
test("Разрешённая сервером передача контекста не превращается в медицинскую гарантию", () => {
  const html=profileMarkup(true);
  assert.match(html,/Подбор лечебного питания по диагнозу/);
  assert.doesNotMatch(html,/Заболевания и препараты сохраняются в профиле, но не участвуют в подборе/);
  assert.match(html,/Проверка не подтверждает медицинскую безопасность/);
});
test("Диагноз не преобразуется в запреты при сохранении профиля", () => {
  const payload=mod.profileUpdatePayload({...mod.EMPTY_PROFILE}, {conditions:"синтетическое состояние",
    medications:"синтетический препарат",allergies:"молоко",exclusions:"арахис"});
  assert.deepEqual(Array.from(payload.exclusions),["арахис"]);
  assert.deepEqual(Array.from(payload.allergies),["молоко"]);
  assert.deepEqual(Array.from(payload.conditions),["синтетическое состояние"]);
});
