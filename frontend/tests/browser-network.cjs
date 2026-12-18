const assert = require("node:assert/strict");
const { mkdirSync } = require("node:fs");
const { chromium } = require(process.env.SMARTBITE_PLAYWRIGHT_PATH || "playwright");

const web = process.env.SMARTBITE_TEST_WEB_URL || "http://localhost:13000";
const api = process.env.SMARTBITE_TEST_API_ORIGIN || "http://localhost:18000";
const screenshots = process.env.SMARTBITE_TEST_SCREENSHOTS || "/tmp/smartbite-browser-check";

async function run() {
  mkdirSync(screenshots, { recursive: true });
  const browser = await chromium.launch({
    executablePath: process.env.SMARTBITE_CHROME_PATH === "bundled" ? undefined : process.env.SMARTBITE_CHROME_PATH || "/usr/bin/google-chrome",
    headless: true, args: ["--no-sandbox"],
  });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    const network = await context.newCDPSession(page);
    await network.send("Network.enable");
    const edge = process.env.SMARTBITE_TEST_NETWORK_PROFILE === "edge";
    await network.send("Network.emulateNetworkConditions", edge ? {
      offline: false, latency: 800, downloadThroughput: 24 * 1024,
      uploadThroughput: 8 * 1024, connectionType: "cellular2g",
    } : {
      offline: false, latency: 300, downloadThroughput: 80 * 1024,
      uploadThroughput: 30 * 1024, connectionType: "cellular3g",
    });
    await page.goto(`${web}/mvp`, { timeout: 60000 });
    const products = page.getByLabel("Продукты", { exact: true });
    const submit = page.getByRole("button", { name: "Подобрать рецепт", exact: false });
    await products.fill("рис, томат");
    const comment = page.getByLabel("Пожелания к рецепту", { exact: false });
    const wishes = "На двоих.\nСоус подать отдельно.";
    await comment.fill(wishes);
    const initialRequest = page.waitForRequest(`${api}/api/v1/mvp/recipes/generate`);
    await submit.click();
    const request = await initialRequest;
    assert.ok(request.headers()["x-request-id"]);
    assert.equal(request.postDataJSON().request_context, wishes);
    await page.locator(".mvp-result.has-recipe h2").waitFor();
    const title = await page.locator(".mvp-result.has-recipe h2").innerText();

    await page.route(`${api}/api/v1/mvp/recipes/generate`, (route) => route.abort("internetdisconnected"), { times: 1 });
    await submit.click();
    await page.locator(".mvp-error").waitFor();
    assert.match(await page.locator(".mvp-error").innerText(), /связаться|соединение/);
    assert.equal(await products.inputValue(), "рис, томат");
    assert.equal(await comment.inputValue(), wishes);
    assert.equal(await page.locator(".mvp-result.has-recipe h2").innerText(), title);
    assert.equal(await submit.isEnabled(), true);

    await page.route(`${api}/api/v1/mvp/recipes/generate`, (route) => route.fulfill({
      status: 503, contentType: "application/json",
      headers: { "Access-Control-Allow-Origin": web },
      body: JSON.stringify({ detail: "Генератор временно недоступен. Попробуйте ещё раз." }),
    }), { times: 1 });
    await submit.click();
    await page.locator(".mvp-error").filter({ hasText: "временно недоступен" }).waitFor();
    assert.equal(await comment.inputValue(), wishes);
    assert.equal(await page.locator(".mvp-result.has-recipe h2").innerText(), title);
    assert.equal(await submit.isEnabled(), true);
    const repeated = page.waitForResponse(`${api}/api/v1/mvp/recipes/generate`);
    await submit.click();
    assert.equal((await repeated).status(), 200);
    await page.waitForFunction(() => !document.querySelector(".mvp-error"));
    await page.screenshot({ path: `${screenshots}/mvp-network-desktop.png`, fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    await page.screenshot({ path: `${screenshots}/mvp-network-mobile.png`, fullPage: true });
    assert.deepEqual(errors, []);
    console.log(`Профиль сети: ${edge ? "EDGE, 800 мс, 24/8 КБ/с" : "3G, 300 мс, 80/30 КБ/с"}`);
    console.log("Браузер: медленная сеть, обрыв связи, HTTP 503, повторная попытка, сохранение ввода и результата, корреляция и мобильный экран — успешно.");
  } finally { await browser.close(); }
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
