// После npm run build: только loopback и вымышленные данные, без браузера и внешнего API.
const assert = require("node:assert/strict");
const http = require("node:http");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { setTimeout: delay } = require("node:timers/promises");

const address = "127.0.0.1";
const token = "A_0-".repeat(8);
const base = "http://" + address + ":3087";
const url = base + "/shared/" + token;
const recipe = {
  title: 'Овощи & рис "Вок"', preparation_time_minutes: 20,
  ingredients: [{ name: "морковь", quantity: "100 г", privateNote: "PRIVATE" }],
  steps: [{ instruction: "Нарежьте морковь.", duration_minutes: 2, review: "PRIVATE" }],
  missing_products: [], warning: "Проверьте состав.", author_email: "PRIVATE",
};
const calls = [];
let status = 200;
const api = http.createServer((req, res) => {
  calls.push([req.method, req.url, req.headers.cookie, req.headers.authorization]);
  res.writeHead(status, { "Content-Type": "application/json" });
  res.end(JSON.stringify(status === 200 ? recipe : { detail: "PRIVATE" }));
});

async function request(agent, expectedCalls = 1, target = url) {
  const before = calls.length;
  const response = await fetch(target, {
    headers: { "User-Agent": agent, Cookie: "synthetic=session", Authorization: "Bearer synthetic" },
    redirect: "error", signal: AbortSignal.timeout(7000),
  });
  assert.equal(response.status, 200);
  const html = await response.text();
  assert.equal(calls.length - before, expectedCalls, "Число запросов на одну страницу");
  if (expectedCalls) assert.deepEqual(calls.at(-1), ["GET", "/api/shared/recipes/" + token, undefined, undefined]);
  assert.match(response.headers.get("cache-control") || "", /no-store/);
  assert.ok(!html.includes("PRIVATE"), "Личные поля оказались в HTML");
  const head = html.match(/<head>([\s\S]*?)<\/head>/)?.[1];
  const body = html.split("<body>")[1]?.split("<script")[0];
  assert.ok(head && body, "Не найдены head или исходная разметка страницы");
  assert.match(head, /name="robots" content="[^"]*noindex/);
  return { head, body, html };
}

async function check() {
  api.listen(8000, address);
  await once(api, "listening");
  let next;
  try {
    next = spawn(process.execPath, [".next/standalone/server.js"], {
      stdio: "ignore",
      env: { HOSTNAME: address, PORT: "3087", NODE_ENV: "production",
        NEXT_TELEMETRY_DISABLED: "1", SMARTBITE_SHARED_API_HOST: address },
    });
    const deadline = Date.now() + 12000;
    while (true) {
      assert.ok(next.exitCode === null && Date.now() < deadline, "Next.js не запустился");
      const res = await fetch(base + "/", { signal: AbortSignal.timeout(2000) }).catch(() => null);
      if (res) {
        await res.arrayBuffer();
        assert.equal(res.status, 200);
        break;
      }
      await delay(150);
    }
    for (const agent of ["TelegramBot (like TwitterBot)", "vkShare", "SmartBite-Preview-Check"]) {
      const { head, body } = await request(agent);
      assert.match(head, /<title>Овощи &amp; рис (?:&quot;|")Вок(?:&quot;|") — SmartBite<\/title>/);
      assert.match(head, /property="og:title" content="Овощи &amp; рис &quot;Вок&quot;"/);
      assert.match(head, /property="og:description" content="20 мин · Ингредиенты: морковь\."/);
      assert.match(head, /name="twitter:title" content="Овощи &amp; рис/);
      assert.ok(!head.includes(token));
      assert.match(body, /<h1>Овощи &amp; рис/);
      assert.match(body, /100 г/);
      assert.match(body, /Список покупок/);
      assert.doesNotMatch(body, /type="checkbox"|Скопировать список/);
      assert.match(body, /Нарежьте морковь\./);
      assert.doesNotMatch(body, /Открываем рецепт/);
    }
    status = 404;
    const revoked = await request("vkShare");
    assert.match(revoked.body, /Эта ссылка больше не работает/);
    assert.doesNotMatch(revoked.html, /Овощи|морковь/);
    status = 503;
    const offline = await request("TelegramBot");
    assert.doesNotMatch(offline.html, /Овощи|морковь/);
    assert.match(offline.body, /Открываем рецепт/);
    const invalid = await request("SmartBite-Preview-Check", 0, base + "/shared/invalid");
    assert.match(invalid.body, /Рецепт недоступен/);
    console.log("Публичная ссылка: исходные head и HTML, отзыв, сбой и невалидная ссылка проверены.");
  } finally {
    if (next && next.exitCode === null && next.signalCode === null) {
      const stopped = once(next, "exit");
      const timer = setTimeout(() => next.kill("SIGKILL"), 3000);
      next.kill("SIGTERM");
      try { await stopped; } finally { clearTimeout(timer); }
    }
    api.close();
    api.closeAllConnections();
  }
}

check().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
