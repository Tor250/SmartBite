const assert = require("node:assert/strict");
const { mkdirSync } = require("node:fs");
const { chromium } = require(process.env.SMARTBITE_PLAYWRIGHT_PATH || "playwright");

const web = process.env.SMARTBITE_TEST_WEB_URL || "http://localhost:3001";
const proxy = process.env.SMARTBITE_TEST_PROXY || "http://127.0.0.1:8011";
const apiOrigin = process.env.SMARTBITE_TEST_API_ORIGIN || "http://localhost:8000";
const screenshots = process.env.SMARTBITE_TEST_SCREENSHOTS || "/tmp/smartbite-browser-check";
const email = `browser-${Date.now()}@example.test`;
const password = "synthetic-test-password-123";
const newPassword = "synthetic-new-password-456";

async function run() {
  mkdirSync(screenshots, { recursive: true });
  const browser = await chromium.launch({
    executablePath: process.env.SMARTBITE_CHROME_PATH || "/usr/bin/google-chrome",
    headless: true, args: ["--no-sandbox"],
  });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
    const page = await context.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await context.route(`${apiOrigin}/api/**`, async (route) => {
      const response = await route.fetch({ url: route.request().url().replace(apiOrigin, proxy) });
      await route.fulfill({ response });
    });
    const code = async (purpose) => {
      const result = await context.request.get(`${proxy}/__tests/mail/${email}/${purpose}`);
      assert.equal(result.status(), 200);
      return (await result.json()).code;
    };
    const dialog = page.getByRole("dialog");
    const openAccount = async () => {
      await page.locator(".account-chip").click();
      await dialog.waitFor();
    };
    const login = async (value) => {
      await page.getByRole("button", { name: "Войти", exact: true }).first().click();
      await dialog.getByLabel("Электронная почта").fill(email);
      await dialog.getByLabel("Пароль", { exact: true }).fill(value);
      await dialog.locator('button[type="submit"]').click();
      await dialog.waitFor({ state: "hidden" });
    };

    await page.goto(web);
    await page.getByLabel("Из каких продуктов готовим?").fill("рис, томат");
    const freeComment = "На двоих.\nХочу рассыпчатый рис, соус подать отдельно.";
    await page.getByLabel("Что ещё учесть?", { exact: false }).fill(freeComment);
    await page.getByRole("checkbox", { name: "Сковорода на плите", exact: true }).check();
    await page.getByRole("checkbox", { name: "Духовка", exact: true }).check();
    await page.getByRole("button", { name: "+ Другой вариант", exact: true }).click();
    await page.getByLabel("Свой вариант", { exact: true }).fill("Казан");
    await page.getByRole("button", { name: "Добавить", exact: true }).click();
    await page.getByLabel("Свой вариант", { exact: true }).fill("  кАзАн  ");
    assert.equal(await page.getByRole("button", { name: "Добавить", exact: true }).isDisabled(), true);
    await page.getByLabel("Свой вариант", { exact: true }).fill("");
    await page.screenshot({ path: `${screenshots}/request-desktop.png`, fullPage: true });
    const initialRequest = page.waitForRequest(`${apiOrigin}/api/v1/recipes/generate`);
    await page.getByRole("button", { name: "Подобрать рецепт", exact: false }).first().click();
    const initialPayload = (await initialRequest).postDataJSON();
    assert.ok(initialPayload.request_context.includes(freeComment));
    assert.deepEqual(initialPayload.equipment, ["Сковорода на плите", "Духовка", "Казан"]);
    await page.locator(".recipe-result h2").waitFor();
    await page.getByRole("button", { name: "Задать вопрос", exact: true }).click();
    await page.getByPlaceholder("Что объяснить подробнее?").fill("Как проверить готовность риса?");
    const anonymousRefinement = page.waitForResponse(`${apiOrigin}/api/v1/recipes/refine`);
    await page.getByRole("button", { name: "Отправить пожелание", exact: false }).click();
    const anonymousResponse = await anonymousRefinement;
    assert.equal(anonymousResponse.status(), 200);
    const refinementPayload = anonymousResponse.request().postDataJSON();
    assert.equal(refinementPayload.source.mode, "from_products");
    assert.ok(refinementPayload.source.request_context.includes(freeComment));
    assert.deepEqual(refinementPayload.recipe.ingredients.map((item) => item.name), ["рис", "томат"]);
    await page.getByRole("button", { name: "Другой рецепт по тем же вводным", exact: true }).click();
    const replacementComment = "Хочу другое блюдо.\nСоус подать отдельно.";
    await page.getByLabel("Что учесть в новом рецепте?", { exact: false }).fill(replacementComment);
    const replacement = page.waitForResponse(`${apiOrigin}/api/v1/recipes/refine`);
    await page.getByRole("button", { name: "Предложить другой рецепт", exact: false }).click();
    const replacementResponse = await replacement;
    assert.equal(replacementResponse.status(), 200);
    assert.equal(replacementResponse.request().postDataJSON().instruction, replacementComment);
    assert.equal(replacementResponse.request().postDataJSON().scope, "replace");
    await page.getByRole("button", { name: "Изменить запрос", exact: false }).click();
    await page.getByRole("button", { name: "Войти", exact: true }).first().click();
    await dialog.getByRole("button", { name: "Регистрация", exact: true }).click();
    await dialog.getByLabel("Электронная почта").fill(email);
    await dialog.getByLabel("Пароль", { exact: true }).fill(password);
    await dialog.getByRole("button", { name: "Зарегистрироваться", exact: true }).click();
    await dialog.getByRole("heading", { name: "Подтвердите почту" }).waitFor();
    const verification = await code("email_verification");
    await dialog.getByLabel("Код из письма").fill(String((Number(verification) + 1) % 1_000_000).padStart(6, "0"));
    await dialog.getByRole("button", { name: "Подтвердить и войти" }).click();
    await dialog.getByRole("alert").waitFor();
    assert.match(await dialog.getByRole("alert").innerText(), /Код неверен/);
    await dialog.getByLabel("Код из письма").fill(verification);
    await dialog.getByRole("button", { name: "Подтвердить и войти" }).click();
    await dialog.getByRole("button", { name: "Пропустить, заполню позже" }).click();
    await dialog.waitFor({ state: "hidden" });

    await openAccount();
    await dialog.getByLabel("Предпочтения в еде", { exact: false }).fill("итальянская кухня");
    await dialog.getByLabel("Продукты, которые не предлагать", { exact: false }).fill("молоко");
    await page.screenshot({ path: `${screenshots}/profile-desktop.png`, fullPage: true });
    await dialog.getByRole("button", { name: "Сохранить профиль", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
    await page.getByLabel("Вкусы и стиль", { exact: false }).fill("неострое");
    await page.getByLabel("Из каких продуктов готовим?").fill("рис, томат");
    await page.getByRole("button", { name: "Подобрать рецепт", exact: false }).first().click();
    await page.locator(".recipe-result h2").waitFor();
    const title = await page.locator(".recipe-result h2").innerText();
    await page.getByRole("button", { name: "Немного изменить", exact: true }).click();
    await page.getByPlaceholder("Например: замени рис на булгур; сделай соус менее острым").fill("Опиши приготовление подробнее");
    const accountRefinement = page.waitForResponse((response) => /\/api\/recipes\/\d+\/refine$/.test(response.url()));
    await page.getByRole("button", { name: "Отправить пожелание", exact: false }).click();
    const accountResponse = await accountRefinement;
    assert.equal(accountResponse.status(), 200);
    const changedRecipe = await accountResponse.json();
    assert.equal(changedRecipe.mode, "from_products");
    assert.ok(changedRecipe.parent_recipe_id);
    await page.getByRole("button", { name: "Сохранить в книгу", exact: true }).click();
    await page.getByRole("button", { name: "В книге рецептов ✓" }).waitFor();
    await page.locator(".rating-row > div").first().getByRole("button", { name: "Да", exact: true }).click();
    await page.locator(".feedback-box").getByLabel("Комментарий", { exact: false }).fill("Приготовлю ещё");
    await page.getByRole("button", { name: "Сохранить отзыв", exact: true }).click();
    await page.getByRole("button", { name: "Оценка сохранена ✓" }).waitFor();
    await page.getByRole("button", { name: "Поделиться", exact: false }).click();
    const link = page.locator("a.share-link");
    await link.waitFor();
    const shareUrl = await link.getAttribute("href");
    const shared = await context.newPage();
    await shared.goto(shareUrl);
    await shared.getByRole("heading", { name: title, exact: true }).waitFor();
    assert.equal(await shared.locator("body").innerText().then((text) => text.includes(email)), false);

    await page.getByRole("button", { name: "Книга рецептов", exact: true }).click();
    await page.locator(".library-card").waitFor();
    assert.equal(await page.locator(".library-card").count(), 1);
    await page.getByLabel("Найти рецепт").fill("несуществующий ингредиент");
    await page.getByRole("heading", { name: "Ничего не нашлось" }).waitFor();
    await page.getByLabel("Найти рецепт").fill("томат");
    await page.locator(".library-card").click();
    await page.locator(".recipe-result h2").waitFor();
    assert.equal(await page.locator(".feedback-box").getByLabel("Комментарий", { exact: false }).inputValue(), "Приготовлю ещё");
    await page.getByRole("button", { name: "Изменить запрос", exact: false }).click();
    assert.equal(await page.getByLabel("Из каких продуктов готовим?").inputValue(), "рис, томат");
    await openAccount();
    assert.equal(await dialog.getByLabel("Предпочтения в еде", { exact: false }).inputValue(), "итальянская кухня");
    assert.equal(await dialog.getByLabel("Продукты, которые не предлагать", { exact: false }).inputValue(), "молоко");
    await dialog.getByRole("button", { name: "Закрыть", exact: true }).click();

    await page.getByRole("tab", { name: "По настроению", exact: false }).click();
    await page.getByLabel("Чего хочется?").fill("быстрый ужин");
    await page.getByRole("button", { name: "Подобрать рецепт", exact: false }).first().click();
    await page.locator(".recipe-result h2").filter({ hasText: "овощной рис" }).waitFor();
    assert.match(await page.locator(".missing-box").innerText(), /лук/);
    await page.getByRole("button", { name: "Изменить запрос", exact: false }).click();

    await openAccount();
    await dialog.getByLabel("Предпочтения", { exact: false }).fill("без жарки");
    await dialog.getByRole("button", { name: "Сохранить профиль", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
    await openAccount();
    assert.equal(await dialog.getByLabel("Предпочтения", { exact: false }).inputValue(), "без жарки");
    await dialog.getByRole("button", { name: "Выйти", exact: true }).click();
    await dialog.waitFor({ state: "hidden" });
    assert.equal(await page.getByLabel("Из каких продуктов готовим?").inputValue(), "");
    assert.equal(await page.locator(".history-section").count(), 0);
    assert.equal(await page.evaluate(() => sessionStorage.getItem("smartbite-token")), null);

    await page.getByRole("button", { name: "Войти", exact: true }).first().click();
    await dialog.getByRole("button", { name: "Забыли пароль?" }).click();
    await dialog.getByLabel("Электронная почта").fill(email);
    await dialog.getByRole("button", { name: "Получить код", exact: true }).click();
    await dialog.getByRole("heading", { name: "Новый пароль" }).waitFor();
    await dialog.getByLabel("Код из письма").fill(await code("password_reset"));
    await dialog.getByLabel("Новый пароль", { exact: true }).fill(newPassword);
    await dialog.getByRole("button", { name: "Сохранить новый пароль" }).click();
    await dialog.getByRole("heading", { name: "С возвращением" }).waitFor();
    await dialog.getByLabel("Пароль", { exact: true }).fill(newPassword);
    await dialog.locator('button[type="submit"]').click();
    await dialog.waitFor({ state: "hidden" });
    await page.getByRole("button", { name: "Книга рецептов", exact: true }).click();
    await page.locator(".library-card").waitFor();
    await page.screenshot({ path: `${screenshots}/library-desktop.png`, fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.screenshot({ path: `${screenshots}/library-mobile.png`, fullPage: true });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    await page.getByRole("button", { name: "Включить ночную расцветку" }).click();
    await page.waitForFunction(() => {
      const shell = document.querySelector('.page-shell[data-theme="night"]');
      return shell && getComputedStyle(shell).backgroundColor === "rgb(23, 27, 27)"
        && getComputedStyle(shell).color === "rgb(240, 240, 230)";
    });
    assert.equal(await page.locator(".library-card h2").evaluate((heading) => getComputedStyle(heading).color), "rgb(240, 240, 230)");
    await page.screenshot({ path: `${screenshots}/library-night-mobile.png`, fullPage: true });
    await page.locator(".library-card").click();
    await page.locator(".recipe-result h2").waitFor();
    page.once("dialog", (confirmation) => confirmation.accept());
    await page.getByRole("button", { name: "Удалить рецепт", exact: true }).click();
    await page.getByRole("heading", { name: "Здесь будут любимые рецепты" }).waitFor();
    await shared.reload();
    await shared.getByRole("heading", { name: "Рецепт недоступен" }).waitFor();
    assert.deepEqual(errors, []);
    await context.close();
    console.log("Браузер: регистрация, неверный код, подтверждение, генерация, книга, отзыв, ссылка, выход, восстановление, повторный вход, поиск, удаление и мобильная расцветка — успешно.");
  } finally { await browser.close(); }
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
