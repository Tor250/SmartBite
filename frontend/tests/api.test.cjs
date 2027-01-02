const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");

const source = readFileSync(path.join(__dirname, "../app/api.ts"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText;

function client(fetch, apiUrl = "https://api.example.test") {
  const exports = {};
  const clock = {
    active: false,
    fire: null,
    setTimeout(callback, delay) {
      assert.equal(delay, 35_000);
      this.active = true;
      this.fire = callback;
      return 1;
    },
    clearTimeout(id) {
      assert.equal(id, 1);
      this.active = false;
    },
  };
  vm.runInNewContext(compiled, {
    exports, fetch, window: clock, AbortController, Error,
    process: { env: { NEXT_PUBLIC_API_URL: apiUrl } },
    crypto: { randomUUID: () => "synthetic-request-id" },
  });
  return { ...exports, clock };
}

function response(payload, status = 200) {
  return { ok: status < 400, status, json: async () => payload };
}

function abortedError() {
  return Object.assign(new Error("synthetic abort"), { name: "AbortError" });
}

test("Отказ текущей авторизованной сессии уведомляет интерфейс и остаётся HTTP-ошибкой", async () => {
  for (const [status, code, reason] of [[401, "", "expired"], [403, "EMAIL_NOT_VERIFIED", "verification"]]) {
    const api = client(async () => response({ detail: { message: "Повторите вход", code } }, status)), events = [];
    const stop = api.watchSessionRejections(event => events.push(event));
    await assert.rejects(api.api("/api/profile", {}, "synthetic-token"), { status });
    assert.deepEqual(JSON.parse(JSON.stringify(events)), [{ token: "synthetic-token", reason }]);
    stop(); await assert.rejects(api.api("/api/profile", {}, "synthetic-token")); assert.equal(events.length, 1);
  }
});

test("Пароль, гостевой запрос, запрет прав и временный сбой не завершают действующую сессию", async () => {
  for (const [path, status, token, code] of [["/api/auth/login", 401, "synthetic-token", ""],
    ["/api/auth/email/verify?mode=test", 401, "synthetic-token", ""],
    ["/api/auth/logout", 401, "synthetic-token", ""], ["/api/profile", 401, undefined, ""],
    ["/api/admin/operations", 403, "synthetic-token", ""], ["/api/profile", 429, "synthetic-token", ""],
    ["/api/profile", 503, "synthetic-token", "EMAIL_NOT_VERIFIED"]]) {
    const api = client(async () => response({ detail: { code } }, status)), events = [];
    api.watchSessionRejections(event => events.push(event));
    await assert.rejects(api.api(path, {}, token)); assert.equal(events.length, 0);
  }
});

test("Переопределённый Authorization не ошибочно отзывает переданный аргументом токен", async () => {
  for (const headers of [{ authorization: "Bearer other" }, [["AUTHORIZATION", "Bearer other"]],
    { has: name => name === "authorization" }]) {
    const api = client(async () => response({}, 401));
    let count = 0; api.watchSessionRejections(() => count++);
    await assert.rejects(api.api("/api/profile", { headers }, "synthetic-token"), { status: 401 });
    assert.equal(count, 0);
  }
});

test("Отменённый ответ не вызывает восстановление, а ошибка слушателя не скрывает отказ", async () => {
  const external = new AbortController();
  const api = client(async () => { external.abort(); return response({}, 401); });
  let count = 0; api.watchSessionRejections(() => count++);
  await assert.rejects(api.api("/api/profile", { signal: external.signal }, "synthetic-token"));
  assert.equal(count, 0);
  const live = client(async () => response({}, 401));
  live.watchSessionRejections(() => { throw new Error("synthetic UI failure"); });
  live.watchSessionRejections(() => count++);
  await assert.rejects(live.api("/api/profile", {}, "synthetic-token"), { status: 401 }); assert.equal(count, 1);
});

test("JSON-запрос передаёт корреляцию, токен и запрет кеширования", async () => {
  let sent;
  const api = client(async (url, init) => {
    sent = { url, init };
    return response({ title: "Рис" });
  });
  assert.equal((await api.api("/recipe", {}, "synthetic-token")).title, "Рис");
  assert.equal(sent.url, "https://api.example.test/recipe");
  assert.equal(sent.init.cache, "no-store");
  assert.equal(sent.init.headers.Authorization, "Bearer synthetic-token");
  assert.equal(sent.init.headers["X-Request-ID"], "synthetic-request-id");
  assert.equal(api.clock.active, false);
});

test("На сервере API доступен по относительному пути того же сайта", async () => {
  let sent;
  const api = client(async (url) => {
    sent = url;
    return response({ status: "ok" });
  }, "");
  await api.api("/api/health");
  assert.equal(sent, "/api/health");
});

test("Ошибка API сохраняет код, HTTP-статус и понятный текст", async () => {
  const api = client(async () => response({ detail: {
    code: "EMAIL_NOT_VERIFIED", message: "Подтвердите адрес.",
  } }, 403));
  await assert.rejects(api.api("/profile"), (error) => {
    assert.ok(error instanceof api.ApiError);
    assert.equal(error.status, 403);
    assert.equal(error.code, "EMAIL_NOT_VERIFIED");
    assert.equal(error.message, "Подтвердите адрес.");
    return true;
  });
  assert.equal(api.clock.active, false);
});

test("Поддерживаются сообщения генератора и строковый detail", async () => {
  for (const payload of [{ message: "Измените запрос.", code: "RECIPE_REJECTED" }, { detail: "Измените запрос." }]) {
    const api = client(async () => response(payload, 422));
    await assert.rejects(api.api("/recipe"), { message: "Измените запрос.", status: 422 });
  }
});

test("Ответ 204 не требует JSON", async () => {
  const api = client(async () => ({ ok: true, status: 204, json: () => assert.fail("У ответа нет тела") }));
  assert.equal(await api.api("/logout"), undefined);
});

test("Обрыв сети возвращает понятную ошибку и снимает таймер", async () => {
  const api = client(async () => { throw new Error("synthetic network failure"); });
  await assert.rejects(api.api("/recipe"), { status: 0, code: "NETWORK_ERROR", message: /Не удалось связаться/ });
  assert.equal(api.clock.active, false);
});

test("Пустой ответ с ошибкой сохраняет HTTP-статус", async () => {
  const api = client(async () => ({ ok: false, status: 503, json: async () => { throw new Error("not JSON"); } }));
  await assert.rejects(api.api("/recipe"), { status: 503, message: /Не удалось выполнить запрос/ });
});

test("Тайм-аут действует и при переданном внешнем сигнале", async () => {
  const external = new AbortController();
  const api = client((_url, { signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener("abort", () => reject(abortedError()), { once: true });
  }));
  const pending = api.api("/recipe", { signal: external.signal });
  api.clock.fire();
  await assert.rejects(pending, { status: 0, code: "CLIENT_TIMEOUT", message: /не ответил вовремя/ });
  assert.equal(external.signal.aborted, false);
  assert.equal(api.clock.active, false);
});

test("Тайм-аут охватывает получение тела после HTTP-заголовков", async () => {
  const api = client(async (_url, { signal }) => ({
    ok: true, status: 200,
    json: () => new Promise((_resolve, reject) => {
      signal.addEventListener("abort", () => reject(abortedError()), { once: true });
    }),
  }));
  const pending = api.api("/recipe");
  await new Promise(setImmediate);
  assert.equal(api.clock.active, true);
  api.clock.fire();
  await assert.rejects(pending, { status: 0, code: "CLIENT_TIMEOUT", message: /не ответил вовремя/ });
  assert.equal(api.clock.active, false);
});

test("Внешняя отмена прерывает общий запрос", async () => {
  const external = new AbortController();
  const api = client((_url, { signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener("abort", () => reject(abortedError()), { once: true });
  }));
  const pending = api.api("/recipe", { signal: external.signal });
  external.abort();
  await assert.rejects(pending, { status: 0, code: "", message: "Запрос отменён." });
  assert.equal(api.clock.active, false);
});

test("Код обращения берётся из безопасного серверного заголовка", async () => {
  const api = client(async () => ({ ...response({ detail: "Не удалось получить рецепт." }, 503),
    headers: { get: () => "server-request-42" } }));
  await assert.rejects(api.api("/api/v1/recipes/generate"), (error) => {
    assert.equal(error.requestId, "server-request-42");
    assert.equal(api.generationErrorMessage(error, "Ошибка"), "Не удалось получить рецепт.");
    return true;
  });
});
test("При отсутствии или плохом ID остаётся корреляция отправленного запроса", async () => {
  for (const id of ["bad\nheader", "x".repeat(65), null]) {
    const api = client(async () => ({ ...response({ detail: "Ошибка." }, 422), headers: { get: () => id } }));
    await assert.rejects(api.api("/api/v1/recipes/generate"), (error) => {
      assert.equal(error.requestId, "synthetic-request-id");
      assert.doesNotMatch(api.generationErrorMessage(error, "Ошибка"), /bad|x{65}/);
      return true;
    });
  }
});
test("Локальная ошибка не получает выдуманный код обращения", () => {
  const api = client(async () => response({}));
  assert.equal(api.generationErrorMessage(new Error("Локальная проверка."), "Запасной текст"), "Запасной текст");
});

test("При гонке отмены и deadline сохраняется первая причина", async () => {
  for (const first of ["cancel", "timeout"]) {
    const external = new AbortController();
    const api = client((_url, { signal }) => new Promise((_resolve, reject) => {
      signal.addEventListener("abort", () => reject(new Error("PRIVATE_ABORT_REASON")), { once: true });
    }));
    const pending = api.api("/recipe", { signal: external.signal });
    if (first === "cancel") { external.abort(); api.clock.fire(); }
    else { api.clock.fire(); external.abort(); }
    await assert.rejects(pending, (error) => {
      assert.equal(error.code, first === "timeout" ? "CLIENT_TIMEOUT" : "");
      assert.match(error.message, first === "timeout" ? /не ответил вовремя/ : /отменён/);
      assert.doesNotMatch(error.message, /PRIVATE_/);
      return true;
    });
    assert.equal(api.clock.active, false);
  }
});

test("Прерванное чтение тела HTTP-ошибки сохраняет deadline и серверную корреляцию", async () => {
  const api = client(async (_url, { signal }) => ({
    ok: false, status: 503, headers: { get: () => "server-body-deadline" },
    json: () => new Promise((_resolve, reject) => {
      signal.addEventListener("abort", () => reject(abortedError()), { once: true });
    }),
  }));
  const pending = api.api("/recipe"); await new Promise(setImmediate); api.clock.fire();
  await assert.rejects(pending, { status: 0, code: "CLIENT_TIMEOUT", requestId: "server-body-deadline" });
  assert.equal(api.clock.active, false);
});

test("Нечитаемый успешный ответ не выдаётся за обрыв сети и не раскрывает тело", async () => {
  const api = client(async () => ({ ok: true, status: 200, headers: { get: () => "server-invalid-body" },
    json: async () => { throw new Error("PRIVATE_RESPONSE_CONTENT"); },
  }));
  await assert.rejects(api.api("/recipe"), (error) => {
    assert.equal(error.status, 200); assert.equal(error.code, "");
    assert.equal(error.requestId, "server-invalid-body");
    assert.match(error.message, /прочитать ответ/); assert.doesNotMatch(error.message, /PRIVATE_|соединение/);
    return true;
  });
  assert.equal(api.clock.active, false);
});

test("Посторонний AbortError не приписывается собственному deadline", async () => {
  const api = client(async () => { throw abortedError(); });
  await assert.rejects(api.api("/recipe"), { status: 0, code: "NETWORK_ERROR" });
  assert.equal(api.clock.active, false);
});

test("Заранее отменённый запрос получает отменённый сигнал и освобождает таймер", async () => {
  const external = new AbortController(); external.abort();
  const api = client(async (_url, { signal }) => { assert.equal(signal.aborted, true); throw abortedError(); });
  await assert.rejects(api.api("/recipe", { signal: external.signal }), { status: 0, code: "", message: "Запрос отменён." });
  assert.equal(api.clock.active, false);
});

test("Подписка на внешнюю отмену снимается при успехе и ошибке", async () => {
  for (const fail of [false, true]) {
    const external = new AbortController(), added = [], removed = [];
    const add = external.signal.addEventListener.bind(external.signal);
    const remove = external.signal.removeEventListener.bind(external.signal);
    external.signal.addEventListener = (...args) => { added.push(args); add(...args); };
    external.signal.removeEventListener = (...args) => { removed.push(args); remove(...args); };
    const api = client(async () => { if (fail) throw new Error("synthetic network"); return response({ ok: true }); });
    if (fail) await assert.rejects(api.api("/recipe", { signal: external.signal }));
    else await api.api("/recipe", { signal: external.signal });
    assert.equal(added.length, 1); assert.equal(removed.length, 1);
    assert.equal(added[0][0], "abort"); assert.equal(removed[0][0], "abort");
    assert.equal(added[0][1], removed[0][1]); assert.equal(api.clock.active, false);
  }
});

for (const endpoint of ["/api/recipes/generate", "/api/v1/recipes/generate", "/api/v1/mvp/recipes/generate"]) {
  test(`HTTP 422 указывает поле вместо общей ошибки: ${endpoint}`, async () => {
    let attempts = 0;
    const api = client(async () => {
      attempts++;
      return { ...response({ detail: [
        { loc: ["body", "description"], type: "string_too_long", input: "PRIVATE_INPUT", msg: "PRIVATE_MSG", ctx: { error: "PRIVATE_CTX" } },
      ] }, 422), headers: { get: () => "server-validation-42" } };
    });
    await assert.rejects(api.api(endpoint, { method: "POST", body: "synthetic-body" }), (error) => {
      assert.equal(error.status, 422); assert.equal(error.requestId, "server-validation-42");
      assert.match(error.message, /«Пожелания к рецепту»: сократите текст/);
      assert.doesNotMatch(error.message, /PRIVATE_|description|body|422|Traceback/);
      assert.equal(api.generationErrorMessage(error, "Ошибка"), error.message);
      return true;
    });
    assert.equal(attempts, 1); assert.equal(api.clock.active, false);
  });
}

test("Профиль называет точное поле и номер элемента, не меняя исходные данные", () => {
  const api = client(async () => response({}));
  const detail = [{ loc: ["body", "exclusions", 1], type: "string_too_long", input: "PRIVATE_PROFILE" },
    { loc: ["body", "allergies"], type: "too_long", ctx: { max_length: "PRIVATE_CTX" } }];
  const original = JSON.stringify(detail);
  const message = api.requestValidationMessage(detail, "/api/profile");
  assert.match(message, /«Продукты, которые не предлагать, пункт 2»: сократите текст/);
  assert.match(message, /«Аллергии»: сократите число значений/);
  assert.doesNotMatch(message, /PRIVATE_|exclusions|allergies/);
  assert.equal(JSON.stringify(detail), original);
});

for (const [type, hint] of [
  ["missing", "заполните поле"], ["int_parsing", "укажите целое число"],
  ["greater_than_equal", "проверьте допустимые границы"], ["literal_error", "выберите доступный вариант"],
  ["future_error_type", "проверьте значение"],
]) test(`Закрытая подсказка типа ${type}`, () => {
  const api = client(async () => response({}));
  const message = api.requestValidationMessage([{ loc: ["body", "difficulty_min"], type }], "/api/recipes/generate");
  assert.equal(message, `«Сложность от»: ${hint}.`);
});

test("Границы сложности различаются, повторы одного поля убираются; длинный набор ошибок ограничен", () => {
  const api = client(async () => response({}));
  const range = api.requestValidationMessage([
    { loc: ["body", "difficulty_min"], type: "less_than_equal" },
    { loc: ["body", "difficulty_min"], type: "less_than_equal" },
    { loc: ["body", "difficulty_max"], type: "less_than_equal" },
  ], "/api/recipes/generate");
  assert.equal(range, "«Сложность от»: проверьте допустимые границы. «Сложность до»: проверьте допустимые границы.");
  const message = api.requestValidationMessage(Array.from({ length: 300 }, (_, index) => ({
    loc: ["body", "products", index], type: "string_too_long", input: "PRIVATE_LARGE_INPUT",
  })), "/api/v1/recipes/generate");
  assert.equal((message.match(/«/g) || []).length, 3);
  assert.match(message, /остальные поля/); assert.ok(message.length < 500);
  assert.doesNotMatch(message, /PRIVATE_|пункт 5/);
});

for (const endpoint of ["/api/recipes/17/refine", "/api/recipes/refine-transient", "/api/v1/recipes/refine"]) {
  test(`Уточнение различает комментарий и исходный запрос: ${endpoint}`, () => {
    const api = client(async () => response({}));
    const message = api.requestValidationMessage([
      { loc: ["body", "instruction"], type: "missing" },
      { loc: ["body", "source", "products", 0], type: "string_type" },
    ], endpoint + "?synthetic=1");
    assert.match(message, /«Комментарий к рецепту»: заполните поле/);
    assert.match(message, /«Исходный запрос — Продукты, пункт 1»: укажите текст/);
    assert.doesNotMatch(message, /instruction|source|synthetic/);
  });
}

test("Неизвестные имена, технические loc и отрицательные индексы не отражаются в тексте", () => {
  const api = client(async () => response({}));
  const unsafe = [
    { loc: ["body", "PRIVATE_FIELD"], type: "missing", msg: "PRIVATE_MSG" },
    { loc: ["header", "Authorization"], type: "missing" },
    { loc: ["body", "__proto__"], type: "value_error" },
    { loc: ["body", "products", -1], type: "missing" },
    { loc: ["body", "products", "PRIVATE_INDEX"], type: "missing" },
    { loc: ["body", "description", "PRIVATE_TAIL"], type: "value_error" },
    { loc: ["body"], type: "value_error" }, null, "PRIVATE_ERROR",
  ];
  assert.equal(api.requestValidationMessage(unsafe, "/api/recipes/generate"), null);
  const mixed = api.requestValidationMessage([
    { loc: ["body", "products_text"], type: "string_too_long" }, ...unsafe,
  ], "/api/recipes/generate");
  assert.match(mixed, /«Продукты»: сократите текст/);
  assert.match(mixed, /остальные поля/); assert.doesNotMatch(mixed, /PRIVATE_|Authorization|__proto__/);
});

test("Посторонние маршруты и невалидная оболочка сохраняют прежнюю общую ошибку", async () => {
  for (const endpoint of ["/api/auth/login", "/api/nutrition/estimate", "/unrelated", "/api/recipes/generate-extra"]) {
    const api = client(async () => response({ detail: [{ loc: ["body", "description"], type: "missing" }] }, 422));
    await assert.rejects(api.api(endpoint), { message: "Не удалось выполнить запрос. Попробуйте ещё раз.", status: 422 });
  }
  const api = client(async () => response({}));
  for (const detail of [null, {}, [], false, "PRIVATE_ERROR"]) {
    assert.equal(api.requestValidationMessage(detail, "/api/recipes/generate"), null);
  }
});

test("Человеческое бизнес-сообщение сервера имеет приоритет; чужой HTTP-статус не трактуется как форма", async () => {
  for (const payload of [
    { message: "Уточните исключение вручную.", detail: [{ loc: ["body", "exclusions"], type: "missing" }] },
    { detail: { message: "Уточните исключение вручную.", code: "RECIPE_REJECTED" } },
    { detail: "Уточните исключение вручную." },
  ]) {
    const api = client(async () => response(payload, 422));
    await assert.rejects(api.api("/api/recipes/generate"), { message: "Уточните исключение вручную.", status: 422 });
  }
  const api = client(async () => response({ detail: [{ loc: ["body", "description"], type: "missing" }] }, 503));
  await assert.rejects(api.api("/api/recipes/generate"), { message: "Не удалось выполнить запрос. Попробуйте ещё раз.", status: 503 });
});
