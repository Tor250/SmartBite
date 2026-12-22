const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const source = readFileSync(path.join(__dirname, "../app/library-filters.ts"), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020,
} }).outputText;
const filters = {};
vm.runInNewContext(compiled, { exports: filters, URLSearchParams, URL });
const read = (value = "") => filters.readLibraryFilters(new URLSearchParams(value));

test("Все шесть границ БЖУ сохраняются с поиском, калориями, страницей и возвратом", () => {
  const raw = "protein_min=20.05&protein_max=40&fat_min=0&fat_max=15.5&carbs_min=10&carbs_max=60&kcal_max=500&taste=high";
  const values = read(raw);
  assert.equal(filters.validateLibraryFilters(values), "");
  for (const pathname of ["/history", "/favorites"]) {
    const url = filters.libraryUrl(pathname, "рис", 3, values);
    const query = new URL(url, "https://smartbite.invalid").searchParams;
    assert.equal(query.get("page"), "3");
    assert.equal(query.get("q"), "рис");
    for (const [key, value] of new URLSearchParams(raw)) assert.equal(query.get(key), value);
    assert.equal(filters.libraryReturn(url), url);
  }
});

for (const key of ["protein", "fat", "carbs"]) {
  test("БЖУ: " + key + " допускает ноль, дробь и одну включительную границу", () => {
    for (const raw of [`${key}_min=0`, `${key}_max=0`, `${key}_min=20.05`, `${key}_max=400000`, `${key}_min=1.5&${key}_max=1.5`]) {
      assert.equal(filters.validateLibraryFilters(read(raw)), "", raw);
      for (const [name, value] of new URLSearchParams(raw)) assert.equal(filters.libraryParams("", 1, read(raw)).get(name), value);
    }
  });
  test("БЖУ: " + key + " отклоняет нечисловое, бесконечность, обратный диапазон и неполный расчёт", () => {
    for (const raw of [`${key}_min=-1`, `${key}_max=400001`, `${key}_min=nan`, `${key}_max=Infinity`,
      `${key}_min=word`, `${key}_min=2&${key}_max=1`, `${key}_max=0&kcal_state=unknown`]) {
      assert.notEqual(filters.validateLibraryFilters(read(raw)), "", raw);
    }
  });
}

test("Сброс и прежние ссылки не превращают неизвестные БЖУ в нули", () => {
  const values = read("kcal_state=unknown&time_max=30");
  assert.equal(filters.validateLibraryFilters(values), "");
  for (const key of ["protein", "fat", "carbs"]) {
    for (const edge of ["min", "max"]) {
      assert.equal(values[`${key}_${edge}`], "");
      assert.equal(filters.libraryParams("", 1, values).has(`${key}_${edge}`), false);
    }
  }
  assert.equal(filters.libraryUrl("/favorites", "", 1, read()), "/favorites");
  const cleaned = new URL(filters.libraryReturn("/history?protein_min=0&owner=123&token=synthetic"), "https://smartbite.invalid");
  assert.equal(cleaned.searchParams.get("protein_min"), "0");
  assert.equal(cleaned.searchParams.has("owner"), false);
  assert.equal(cleaned.searchParams.has("token"), false);
});
