const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const source = readFileSync(path.join(__dirname, "../app/library-filters.ts"), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;
const filters = {};
vm.runInNewContext(compiled, { exports: filters, URLSearchParams, URL });
const read = (value = "") => filters.readLibraryFilters(new URLSearchParams(value));

test("Меню возвращает точную календарную неделю без посторонних параметров и внешних адресов", () => {
  assert.equal(filters.menuUrl("2027-01-03"), "/menu?date=2027-01-03");
  assert.equal(filters.libraryReturn("/menu"), "/menu");
  assert.equal(filters.libraryReturn("/menu?date=2027-01-03"), "/menu?date=2027-01-03");
  assert.equal(filters.libraryReturn("/menu?date=2027%2D01%2D03"), "/menu?date=2027-01-03");
  for (const value of ["/menu?date=2027-02-29", "/menu?date=0000-01-01", "/menu?date=2027-01-03#x",
    "/menu?date=2027-01-03&date=2027-01-04", "/menu?date=2027-01-03&token=secret", "/menu?",
    "//evil.test/menu?date=2027-01-03", "/menu/other?date=2027-01-03"]) assert.equal(filters.libraryReturn(value), null);
  for (const value of ["", "2027-02-29", "0000-12-31", "2027-1-01", null, 1]) assert.equal(filters.menuDay(value), false);
  assert.equal(filters.menuDay("2028-02-29"), true);
  assert.throws(() => filters.menuUrl("2027-02-29"));
});

test("Комбинированные фильтры, ноль калорий и поиск сохраняются между страницами", () => {
  const values = read("difficulty_min=2&difficulty_max=4&kcal_min=0&kcal_max=500.5&time_max=30&kcal_state=complete");
  const url = filters.libraryUrl("/history", "  Рис с луком  ", 3, values);
  const actual = new URL(url, "https://smartbite.invalid");
  assert.equal(actual.pathname, "/history");
  for (const [key, value] of Object.entries({ q: "Рис с луком", page: "3", difficulty_min: "2", difficulty_max: "4", kcal_min: "0", kcal_max: "500.5", time_max: "30", kcal_state: "complete" })) {
    assert.equal(actual.searchParams.get(key), value);
  }
  assert.equal(filters.validateLibraryFilters(values), "");
});

test("Сброс и первая страница не оставляют прежние диапазоны", () => {
  assert.equal(filters.libraryUrl("/favorites", "", 1, read()), "/favorites");
  assert.equal(filters.libraryParams("", 1, read("kcal_state=any&difficulty_state=any")).size, 0);
});

test("Неизвестная оценка и неполный расчёт задаются отдельно", () => {
  const values = read("difficulty_state=unknown&kcal_state=unknown");
  assert.equal(filters.validateLibraryFilters(values), "");
  assert.equal(filters.libraryParams("", 1, values).get("kcal_state"), "unknown");
});

test("Ошибочные и противоречивые диапазоны отклоняются до запроса", () => {
  for (const value of ["difficulty_min=0", "difficulty_max=6", "difficulty_min=3&difficulty_max=2", "difficulty_min=2.5",
    "kcal_min=nan", "kcal_max=Infinity", "kcal_min=-1", "kcal_min=400&kcal_max=100",
    "time_min=0", "time_max=1441", "time_min=30&time_max=10", "time_max=1.5",
    "difficulty_state=unknown&difficulty_max=3", "kcal_state=unknown&kcal_min=0"]) {
    assert.notEqual(filters.validateLibraryFilters(read(value)), "", value);
  }
});

test("Возврат из рецепта сохраняет только разрешённый адрес личной библиотеки", () => {
  const original = filters.libraryUrl("/favorites", "рис", 2, read("difficulty_min=2&kcal_max=500"));
  assert.equal(filters.libraryReturn(original), original);
  assert.equal(filters.libraryReturn("/recommendations"), "/recommendations");
  assert.equal(filters.libraryReturn("/recommendations?next=/history"), null);
  for (const value of [null, "", "//evil.test/history", "https://evil.test/history", "/history/../profile", "/history#anchor", "/profile", "/favorites/other", "javascript:alert(1)"]) {
    assert.equal(filters.libraryReturn(value), null);
  }
  const clean = new URL(filters.libraryReturn("/history?page=-1&q=рис&token=secret&redirect=https://evil.test"), "https://smartbite.invalid");
  assert.equal(clean.searchParams.get("page"), null);
  assert.equal(clean.searchParams.get("q"), "рис");
  assert.equal(clean.searchParams.has("token"), false);
  assert.equal(clean.searchParams.has("redirect"), false);
});

test("Режим, включительные даты и часовой пояс сохраняются в URL и возврате", () => {
  const values = filters.readLibraryFilters(new URLSearchParams("mode=preferences&created_from=2026-12-01&created_to=2026-12-19"), "Asia/Tokyo");
  const url = filters.libraryUrl("/history", "рис", 2, values);
  const query = new URL(url, "https://smartbite.invalid").searchParams;
  assert.equal(query.get("mode"), "preferences");
  assert.equal(query.get("created_from"), "2026-12-01");
  assert.equal(query.get("created_to"), "2026-12-19");
  assert.equal(query.get("timezone"), "Asia/Tokyo");
  assert.equal(filters.validateLibraryFilters(values), "");
  assert.equal(filters.libraryReturn(url), url);
});

test("Одна граница даты допустима; заданный в URL пояс не заменяется браузерным", () => {
  for (const bound of ["created_from", "created_to"]) {
    const values = filters.readLibraryFilters(new URLSearchParams(`${bound}=2026-12-19&timezone=America/New_York`), "Asia/Tokyo");
    assert.equal(filters.validateLibraryFilters(values), "");
    assert.equal(filters.libraryParams("", 1, values).get("timezone"), "America/New_York");
  }
  assert.equal(filters.libraryParams("", 1, read("created_from=2026-12-19")).get("timezone"), "Europe/Moscow");
});

test("Сброс убирает режим, даты, часовой пояс и страницу", () => {
  const values = read("mode=from_products&created_to=2026-12-19&timezone=UTC");
  assert.equal(filters.libraryParams("", 1, values).get("mode"), "from_products");
  assert.equal(filters.libraryUrl("/favorites", "", 1, read()), "/favorites");
  assert.equal(filters.libraryParams("", 1, read("mode=any&timezone=UTC")).size, 0);
});

test("Неверные календарные даты, режим и часовой пояс не отправляются", () => {
  for (const value of ["mode=other", "created_from=2026-02-30", "created_to=2026-02-29", "created_from=2026-13-01",
    "created_to=0000-01-01", "created_from=19.12.2026", "created_from=2026-12-20&created_to=2026-12-19",
    "created_to=2026-12-19&timezone=Unknown/Nowhere"]) {
    assert.notEqual(filters.validateLibraryFilters(read(value)), "", value);
  }
  assert.equal(filters.validateLibraryFilters(read("created_from=2024-02-29&created_to=2024-02-29")), "");
});

test("Недоступное определение браузерного пояса использует Europe/Moscow", () => {
  const isolated = {};
  vm.runInNewContext(compiled, { exports: isolated, URLSearchParams, URL,
    Intl: { DateTimeFormat: function () { throw new Error("Unavailable"); } } });
  assert.equal(isolated.libraryTimezone(), "Europe/Moscow");
  assert.equal(filters.libraryTimezone("Asia/Tokyo"), "Asia/Tokyo");
  assert.equal(filters.libraryTimezone("Unknown/Nowhere"), "Europe/Moscow");
});

test("Фильтр собственной оценки вкуса сохраняется в страницах и возврате", () => {
  for (const taste of ["high", "medium", "low", "unrated"]) {
    const values = read("taste=" + taste + "&mode=from_products&difficulty_min=2");
    assert.equal(filters.validateLibraryFilters(values), "");
    for (const path of ["/favorites", "/history"]) {
      const url = filters.libraryUrl(path, "рис", 2, values);
      assert.equal(new URL(url, "https://smartbite.invalid").searchParams.get("taste"), taste);
      assert.equal(filters.libraryReturn(url), url);
    }
  }
  assert.equal(filters.libraryParams("", 1, read("taste=any")).has("taste"), false);
  assert.equal(filters.libraryUrl("/history", "", 1, read()), "/history");
  for (const taste of ["HIGH", "liked", "5", "unknown"]) {
    assert.match(filters.validateLibraryFilters(read("taste=" + taste)), /оценку вкуса/);
  }
});


test("Порядок сохраняется в URL, страницах и возврате, но не становится фильтром", () => {
  for (const sort of ["oldest", "time_asc", "difficulty_asc", "kcal_asc", "protein_desc"]) {
    const values = read("sort=" + sort);
    assert.equal(filters.validateLibraryFilters(values), "");
    assert.equal(filters.hasLibraryFilters(values), false);
    const url = filters.libraryUrl("/favorites", "рис", 3, values);
    assert.equal(new URL(url, "https://smartbite.invalid").searchParams.get("sort"), sort);
    assert.equal(filters.libraryReturn(url), url);
    assert.equal(filters.hasLibraryFilters(read("sort=" + sort + "&taste=high")), true);
  }
  assert.equal(filters.libraryUrl("/history", "", 1, read("sort=newest")), "/history");
  assert.equal(filters.libraryUrl("/history", "", 1, read()), "/history");
  for (const value of ["rating", "TIME_ASC", "created_at desc", "protein_desc;delete"]) {
    assert.match(filters.validateLibraryFilters(read("sort=" + encodeURIComponent(value))), /порядок рецептов/);
  }
});
