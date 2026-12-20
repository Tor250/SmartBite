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
    assert.match(api.generationErrorMessage(error, "Ошибка"), /Код обращения: server-request-42/);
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
  assert.equal(api.generationErrorMessage(new Error("Локальная проверка."), "Запасной текст"), "Локальная проверка.");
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
