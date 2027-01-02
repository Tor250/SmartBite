const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");
function load(file, dependencies = {}) {
  const code = ts.transpileModule(readFileSync(path.join(__dirname, "../app", file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, require: name => dependencies[name] ?? require(name) });
  return exports;
}
const library = load("recipe-library.ts");
const menu = load("week-menu.ts", { "./recipe-library": library });
const archive = load("week-archive.ts", { "./week-menu": menu });
const prefix = "smartbite-week-v1:" + "a".repeat(64) + ":";
const other = "smartbite-week-v1:" + "b".repeat(64) + ":";
const row = { slot: 0, id: 8, batches: 1, done: true };
const plain = value => JSON.parse(JSON.stringify(value));
function storage(values) {
  const map = new Map(values);
  return { length: map.size, key: index => [...map.keys()][index] ?? null,
    getItem: key => { assert.ok(key.startsWith(prefix), "Чужие значения не читаются"); return map.get(key) ?? null; },
    setItem() { assert.fail("Архив не должен менять данные"); }, removeItem() { assert.fail("Архив не должен удалять данные"); } };
}

test("Дата приводит к понедельнику через Новый год и високосный февраль", () => {
  assert.equal(archive.weekForDate("2027-01-03"), "2026-12-28");
  assert.equal(archive.weekForDate("2027-01-04"), "2027-01-04");
  assert.equal(archive.weekForDate("2028-02-29"), "2028-02-28");
  for (const value of ["", "2027-02-29", "2027-13-01", "2027-01-00", "2027-1-4", "2027-01-04T00:00:00Z", "<script>"])
    assert.equal(archive.weekForDate(value), null);
});

test("Список содержит только непустые планы владельца с корректными датами", () => {
  const source = storage([
    [prefix + "2027-01-04", JSON.stringify([row])],
    [prefix + "2026-12-28", JSON.stringify([row, { ...row, slot: 2 }])],
    [other + "2027-01-11", "чужое"],
    [prefix + "2027-01-11", "[]"],
    [prefix + "2027-01-05", JSON.stringify([row])],
    [prefix + "2027-02-29", JSON.stringify([row])],
    [prefix + "2027-01-18", "повреждено"],
    ["другой-раздел", "закрытые данные"],
  ]);
  assert.deepEqual(plain(archive.savedWeeks(source, prefix)), {
    weeks: [{ week: "2027-01-04", dishes: 1 }, { week: "2026-12-28", dishes: 2 }], invalid: 1, truncated: false,
  });
});

test("Недоступное хранилище отличается от пустого и не вызывает удаление", () => {
  assert.deepEqual(plain(archive.savedWeeks(storage([]), prefix)), { weeks: [], invalid: 0, truncated: false });
  assert.throws(() => archive.savedWeeks({ get length() { throw Error("Запрещено"); } }, prefix), /Запрещено/);
  assert.throws(() => archive.savedWeeks(storage([]), ""), /владелец/);
});

test("Дубли при изменении Storage не удваивают неделю", () => {
  const source = storage([[prefix + "2027-01-04", JSON.stringify([row])]]);
  source.length = 2; source.key = () => prefix + "2027-01-04";
  assert.equal(archive.savedWeeks(source, prefix).weeks.length, 1);
});

test("Объём перечисления и число показанных недель ограничены с явным признаком", () => {
  let visits = 0;
  const manyKeys = { length: 3000, key: () => { visits++; return "чужой-раздел"; },
    getItem: () => assert.fail("Не нужно читать чужое значение") };
  assert.equal(archive.savedWeeks(manyKeys, prefix).truncated, true);
  assert.equal(visits, 2000);
  const weeks = Array.from({ length: 105 }, (_, index) =>
    [prefix + menu.shift("2024-01-01", index * 7), JSON.stringify([row])]);
  const result = archive.savedWeeks(storage(weeks), prefix);
  assert.equal(result.weeks.length, 104); assert.equal(result.truncated, true);
  assert.equal(result.weeks[0].week, menu.shift("2024-01-01", 104 * 7));
  assert.equal(result.weeks.at(-1).week, menu.shift("2024-01-01", 7));
});
