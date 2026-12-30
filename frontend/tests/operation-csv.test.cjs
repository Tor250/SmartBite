const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function loadSource(filename, dependencies = {}, globals = {}) {
  const source = readFileSync(path.join(__dirname, "../app", filename), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(compiled, { exports, Intl, URLSearchParams, ...globals, require: (name) => {
    if (Object.prototype.hasOwnProperty.call(dependencies, name)) return dependencies[name];
    if (name === "react" || name === "react/jsx-runtime") return require(name);
    throw new Error("Неожиданный импорт: " + name);
  } });
  return exports;
}
const csv = loadSource("operation-csv.ts");
const queryTools = loadSource("operation-report.ts");
const query = queryTools.operationsQuery("7d", "Europe/Moscow");

function summary(changes = {}) {
  return {
    operations: 12, requests: 10, successful_requests: 7, successes: 8, success_rate: 0.7,
    outcomes: { success: 7, provider_http: 2, refused: 1 },
    provider_calls: 13, provider_attempts: 15, retries: 2, recovered_requests: 1,
    http_429: 0, http_503: 2, pending_attempts: 0,
    latency_p50_ms: 12.3456789, latency_p95_ms: 1234.56789,
    input_tokens: 0, output_tokens: null, thought_tokens: 7, total_tokens: null,
    input_token_calls: 8, output_token_calls: 0, unknown_input_calls: 5, unknown_output_calls: 13,
    estimated_cost: null, ...changes,
  };
}
function report(changes = {}) {
  return {
    period: "custom", timezone: "Europe/Moscow", start_date: "2026-12-01", end_date: "2026-12-19",
    start_utc: "2026-11-30T21:00:00Z", end_utc_exclusive: "2026-12-19T21:00:00+00:00",
    first_record_at: "2026-12-01T10:20:30.123456Z", retention_days: 90,
    coverage: "Произвольный служебный текст не экспортируется", totals: summary(),
    by_operation: [
      { ...summary({ operations: 1, successes: 1 }), operation: "ai_review", mode: "preferences", provider: "gemini" },
      { ...summary(), operation: "generate", mode: "from_products", provider: "demo" },
    ],
    requested_difficulty: { 2: 3 }, equipment: { pan: 4 },
    settings_by_mode: [{
      mode: "from_products", requests: 10, difficulty_ranges: [
        { minimum: null, maximum: null, requests: 2 }, { minimum: 1, maximum: 5, requests: 8 },
      ], equipment: { pan: 4, other: 2 }, equipment_not_specified: 4,
    }],
    product_activity: {
      presented: 8, saved: 5, rated: 4, share_created: 2, liked: 3, suitable: 2,
      taste: { count: 3, mean: 11 / 3, distribution: { 1: 0, 2: 0, 3: 1, 4: 2, 5: 0 } },
      clarity: { count: 0, mean: null, distribution: { 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 } },
      coverage: "Текст отзывов здесь не должен оказаться",
    }, ...changes,
  };
}
function parseCsv(content) {
  const source = content.replace(/^\ufeff/, "");
  const rows = [];
  let row = [], cell = "", quoted = false;
  for (let i = 0; i < source.length; i++) {
    const char = source[i];
    if (char === '"') {
      if (quoted && source[i + 1] === '"') { cell += '"'; i++; }
      else quoted = !quoted;
    } else if (char === "," && !quoted) { row.push(cell); cell = ""; }
    else if (char === "\r" && source[i + 1] === "\n" && !quoted) {
      row.push(cell); rows.push(row); row = []; cell = ""; i++;
    } else {
      assert.ok(char !== "\n" || quoted, "Окончание строки должно быть CRLF");
      cell += char;
    }
  }
  assert.equal(quoted, false);
  assert.equal(cell, "");
  assert.equal(row.length, 0);
  return rows;
}
function metric(rows, section, name, category = "", operation = "", mode = "") {
  const row = rows.find((item) => item[0] === section && item[5] === name && item[4] === category
    && item[1] === operation && item[2] === mode);
  assert.ok(row, "Не найдена строка " + section + ":" + name + ":" + category);
  return row[6];
}

test("CSV содержит BOM, русский заголовок, восемь колонок, CRLF и безопасное имя фактического периода", () => {
  const file = csv.operationsCsvFile(report());
  assert.equal(file.filename, "smartbite-operations-2026-12-01-2026-12-19.csv");
  assert.equal(file.content.charCodeAt(0), 0xfeff);
  assert.ok(file.content.endsWith("\r\n"));
  const rows = parseCsv(file.content);
  assert.deepEqual(rows[0], ["раздел", "операция", "режим", "поставщик", "категория", "метрика", "значение", "единица"]);
  assert.ok(rows.every((row) => row.length === 8));
  assert.equal(metric(rows, "метаданные", "timezone"), "Europe/Moscow");
  assert.equal(metric(rows, "метаданные", "period"), "custom");
  assert.equal(metric(rows, "метаданные", "start_utc"), "2026-11-30T21:00:00Z");
  assert.equal(metric(rows, "метаданные", "end_utc_exclusive"), "2026-12-19T21:00:00+00:00");
  assert.equal(metric(rows, "метаданные", "first_record_at"), "2026-12-01T10:20:30.123456Z");
  assert.equal(metric(rows, "метаданные", "retention_days"), "90");
});

test("Числа, доля и миллисекунды не округляются до экранного форматирования; null не равен нулю", () => {
  const rows = parseCsv(csv.operationsCsvFile(report()).content);
  assert.equal(metric(rows, "итоги", "success_rate"), "0.7");
  assert.equal(metric(rows, "итоги", "latency_p50_ms"), "12.3456789");
  assert.equal(metric(rows, "итоги", "latency_p95_ms"), "1234.56789");
  assert.equal(metric(rows, "итоги", "input_tokens"), "0");
  assert.equal(metric(rows, "итоги", "output_tokens"), "нет данных");
  assert.equal(metric(rows, "итоги", "total_tokens"), "нет данных");
  assert.equal(metric(rows, "итоги", "input_token_calls"), "8");
  assert.equal(metric(rows, "итоги", "output_token_calls"), "0");
  assert.equal(metric(rows, "итоги", "estimated_cost"), "нет данных");
});

test("Исходы и группы операций сохраняют собственные численные поля и закрытые измерения", () => {
  const rows = parseCsv(csv.operationsCsvFile(report()).content);
  assert.equal(metric(rows, "итоги", "outcome", "provider_http"), "2");
  assert.equal(metric(rows, "операции", "operations", "", "ai_review", "preferences"), "1");
  assert.equal(metric(rows, "операции", "successes", "", "ai_review", "preferences"), "1");
  const row = rows.find((item) => item[0] === "операции" && item[1] === "generate" && item[5] === "provider_attempts");
  assert.equal(row[3], "demo");
  assert.equal(row[6], "15");
});

test("Диапазоны, неизвестные границы, выбор оборудования и оценки не становятся нулями или конверсией", () => {
  const rows = parseCsv(csv.operationsCsvFile(report()).content);
  assert.equal(metric(rows, "настройки", "minimum", "диапазон_1", "", "from_products"), "нет данных");
  assert.equal(metric(rows, "настройки", "maximum", "диапазон_2", "", "from_products"), "5");
  assert.equal(metric(rows, "настройки", "requests", "диапазон_2", "", "from_products"), "8");
  assert.equal(metric(rows, "настройки", "equipment", "other", "", "from_products"), "2");
  assert.equal(metric(rows, "действия", "saved"), "5");
  assert.equal(metric(rows, "оценки", "mean", "taste"), String(11 / 3));
  assert.equal(metric(rows, "оценки", "mean", "clarity"), "нет данных");
  assert.equal(metric(rows, "оценки", "distribution", "clarity_1"), "0");
  assert.match(csv.operationsCsvFile(report()).content, /не конверсия одной группы/);
});

test("Пустой отчёт допустим: известные нули остаются нулями, неизвестные значения отмечены отдельно", () => {
  const empty = report({
    totals: summary({ operations: 0, requests: 0, successful_requests: 0, successes: 0, success_rate: null, outcomes: {} }),
    by_operation: [], settings_by_mode: [], requested_difficulty: {}, equipment: {}, first_record_at: null,
  });
  const rows = parseCsv(csv.operationsCsvFile(empty).content);
  assert.equal(metric(rows, "итоги", "requests"), "0");
  assert.equal(metric(rows, "итоги", "success_rate"), "нет данных");
  assert.equal(metric(rows, "метаданные", "first_record_at"), "нет данных");
});

test("CSV quoting сохраняет запятые, кавычки и переносы строк как одну ячейку", () => {
  const value = 'Строка, "кавычки"\r\nЕщё строка';
  assert.equal(csv.csvCell(value), '"Строка, ""кавычки""\r\nЕщё строка"');
  assert.equal(csv.csvCell(null), '"нет данных"');
  assert.equal(csv.csvCell(0), '"0"');
  assert.equal(csv.csvCell(-3), '"-3"');
});

test("CSV injection блокируется и после пробелов, табов, BOM или невидимых префиксов", () => {
  for (const value of ["=1+1", "+SUM(1,2)", "-1+2", "@SUM(1)", "\t=1", " \r\n+1", "\ufeff@X", "\u200b=1", "\0-1"]) {
    assert.equal(csv.csvCell(value)[1], "'");
  }
  assert.equal(csv.csvCell("Обычный текст"), '"Обычный текст"');
});

test("Неизвестные свойства и произвольные coverage, названия, отзывы, URL и личные данные не экспортируются", () => {
  const marker = "PRIVATE_PAYLOAD_SENTINEL";
  const value = report({
    email: marker + "@example.test", token: marker, title: marker, review: marker,
    coverage: "https://example.test/" + marker,
  });
  value.totals.extra_private = marker;
  value.product_activity.coverage = marker;
  value.by_operation[0].private_url = "https://example.test/" + marker;
  const content = csv.operationsCsvFile(value).content;
  assert.doesNotMatch(content, /PRIVATE_PAYLOAD_SENTINEL|https?:\/\/|@example/);
});

test("Произвольные строки в закрытых категориях не попадают в CSV даже при подмене ответа", () => {
  const invalid = [
    report({ by_operation: [{ ...summary(), operation: "=1+1", mode: "from_products", provider: "demo" }] }),
    report({ by_operation: [{ ...summary(), operation: "generate", mode: "mail@example.test", provider: "demo" }] }),
    report({ by_operation: [{ ...summary(), operation: "generate", mode: "from_products", provider: "https://example.test" }] }),
    report({ totals: summary({ outcomes: { "=1+1": 1 } }) }),
    report({ equipment: { "private equipment": 1 } }),
    report({ requested_difficulty: { 6: 1 } }),
  ];
  for (const value of invalid) assert.throws(() => csv.operationsCsvFile(value), /структура отчёта не поддерживается/);
});

test("Невалидные метаданные не могут превратиться в путь, имя файла, ссылку или формулу", () => {
  const invalid = [
    report({ start_date: "../../private" }), report({ end_date: "=1+1" }), report({ start_date: "2026-02-30" }),
    report({ start_date: "2026-12-20" }), report({ timezone: "mail@example.test" }),
    report({ timezone: "Not/A_Zone" }), report({ period: "https://example.test" }),
    report({ first_record_at: "https://example.test" }), report({ totals: summary({ requests: "=1+1" }) }),
    report({ totals: summary({ requests: Infinity }) }), report({ totals: summary({ requests: NaN }) }),
  ];
  for (const value of invalid) assert.throws(() => csv.operationsCsvFile(value));
});

test("Новый owner/query/revision, загрузка, ошибка или отсутствие входа скрывают старый отчёт сразу", () => {
  const value = report();
  const snapshot = { owner: "owner", query, revision: 1, report: value };
  const current = { owner: "owner", query, revision: 1, loading: false, error: "" };
  assert.equal(csv.visibleOperationsReport(snapshot, current), value);
  for (const changes of [{ owner: "other" }, { owner: "" }, { query: "new" }, { revision: 2 }, { loading: true }, { error: "403" }]) {
    assert.equal(csv.visibleOperationsReport(snapshot, { ...current, ...changes }), null);
  }
  assert.equal(csv.visibleOperationsReport(null, current), null);
});

function browserHarness(failAt = "") {
  const events = [], timers = [], blobs = [];
  const link = { href: "", download: "", click() { events.push("click"); if (failAt === "click") throw new Error("synthetic"); }, remove() { events.push("remove"); } };
  const globals = {
    Blob: class { constructor(parts, options) { blobs.push({ parts, options }); } },
    URL: {
      createObjectURL() { events.push("create-url"); return "blob:synthetic"; },
      revokeObjectURL(value) { assert.equal(value, "blob:synthetic"); events.push("revoke-url"); },
    },
    document: {
      createElement(tag) { assert.equal(tag, "a"); if (failAt === "create") throw new Error("synthetic"); return link; },
      body: { appendChild(value) { assert.equal(value, link); events.push("append"); if (failAt === "append") throw new Error("synthetic"); } },
    },
    setTimeout(callback, delay) { assert.equal(delay, 1000); timers.push(callback); },
  };
  return { api: loadSource("operation-csv.ts", {}, globals), events, timers, blobs, link };
}

test("Скачивание использует только текущий отчёт, локальный Blob и безопасное имя; ссылка и URL очищаются", () => {
  const browser = browserHarness();
  browser.api.downloadOperationsCsv(report());
  assert.deepEqual(browser.events, ["create-url", "append", "click", "remove"]);
  assert.equal(browser.link.download, "smartbite-operations-2026-12-01-2026-12-19.csv");
  assert.equal(browser.blobs[0].options.type, "text/csv;charset=utf-8");
  assert.equal(browser.blobs[0].parts[0].charCodeAt(0), 0xfeff);
  assert.equal(browser.timers.length, 1);
  browser.timers[0]();
  assert.equal(browser.events.at(-1), "revoke-url");
});

test("Ошибка локального скачивания всё равно освобождает object URL; невалидный отчёт не создаёт файл", () => {
  for (const failAt of ["create", "append", "click"]) {
    const browser = browserHarness(failAt);
    assert.throws(() => browser.api.downloadOperationsCsv(report()), /synthetic/);
    assert.equal(browser.timers.length, 1);
    browser.timers[0]();
    assert.equal(browser.events.at(-1), "revoke-url");
  }
  const browser = browserHarness();
  assert.throws(() => browser.api.downloadOperationsCsv(report({ timezone: "invalid" })));
  assert.equal(browser.events.length, 0);
});

function renderReport(changes = {}) {
  const state = {
    owner: "owner", query, revision: 1, loading: false, error: "", report: report(), ...changes,
  };
  const snapshot = { owner: "owner", query, revision: 1, report: state.report };
  const values = ["7d", "Europe/Moscow", "", "", state.query, state.revision, snapshot, state.loading, state.error, ""];
  let index = 0;
  const fakeReact = { ...React, useEffect() {}, useState() { return [values[index++], () => {}]; } };
  const component = loadSource("OperationsReport.tsx", {
    react: fakeReact, "./operation-csv": csv, "./operation-report": queryTools,
    "./api": { api() { throw new Error("SSR не должен обращаться к API"); } },
  });
  return renderToStaticMarkup(React.createElement(component.default, { token: state.owner }));
}

test("Кнопка CSV есть только у успешного актуального отчёта; ошибка, новая загрузка и другой аккаунт не дают старый файл", () => {
  assert.match(renderReport(), /Скачать CSV/);
  for (const changes of [{ owner: "other" }, { owner: "" }, { query: "new" }, { revision: 2 }, { loading: true }, { error: "Нет доступа" }]) {
    const html = renderReport(changes);
    assert.doesNotMatch(html, /Скачать CSV|Точные агрегаты загруженного отчёта/);
  }
});

test("Повторы: четыре агрегата в отчёте и CSV, без дополнительных полей и без подмены пропусков", () => {
  const value = report({ repeat_presentations: {
    one_or_more: 8, two_or_more: 3, three_or_more: 0, multiple_days: 2,
    people: ["private-user@example.test"],
  } });
  const html = renderReport({ report: value });
  assert.match(html, /Повторные показы/);
  assert.match(html, /<strong>0<\/strong><span>три показа и более/);
  assert.match(html, /<strong>2<\/strong><span>показы в разные дни/);
  assert.match(html, /Гости и доработки не входят/);
  assert.match(html, /Группы не складываются/);
  const { content } = csv.operationsCsvFile(value);
  const rows = parseCsv(content);
  assert.equal(rows.filter(row => row[0] === "повторные_показы").length, 4);
  assert.deepEqual(["one_or_more", "two_or_more", "three_or_more", "multiple_days"]
    .map(key => metric(rows, "повторные_показы", key)), ["8", "3", "0", "2"]);
  assert.doesNotMatch(html + content, /private-user/);
  assert.doesNotMatch(renderReport({ report: value, loading: true }), /Повторные показы/);
  assert.doesNotMatch(renderReport() + csv.operationsCsvFile(report()).content, /Повторные показы|повторные_показы/);
});
