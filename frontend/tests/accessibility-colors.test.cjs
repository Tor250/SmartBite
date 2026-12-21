const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");

// Расчёт контраста по реальным токенам CSS; браузерную проверку это не заменяет.
const css = readFileSync(path.join(__dirname, "../app/globals.css"), "utf8");
const rules = [...css.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{([^{}]*)\}/g)].map(([, selector, body]) => ({
  selectors: selector.trim().split(/,(?![^()]*\))/).map((value) => value.trim()),
  values: Object.fromEntries([...body.matchAll(/([\w-]+)\s*:\s*([^;]+);?/g)].map(([, key, value]) => [key, value.trim()])),
}));
function rule(selector) {
  return Object.assign({}, ...rules.filter((item) => item.selectors.includes(selector)).map((item) => item.values));
}
const day = rule(":root");
const night = { ...day, ...rule(':is(.page-shell, .shared-page)[data-theme="night"]') };
function resolve(value, tokens) {
  for (let depth = 0; value.startsWith("var(") && depth < 8; depth++) value = tokens[value.slice(4, -1)];
  assert.ok(value, "Неизвестный цвет");
  return value;
}
function luminance(value) {
  if (value === "white") value = "#ffffff";
  assert.match(value, /^#[0-9a-f]{6}$/i);
  const rgb = value.slice(1).match(/../g).map((hex) => parseInt(hex, 16) / 255)
    .map((x) => x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4);
  return rgb[0] * 0.2126 + rgb[1] * 0.7152 + rgb[2] * 0.0722;
}
function contrast(foreground, background, tokens) {
  const values = [luminance(resolve(foreground, tokens)), luminance(resolve(background, tokens))].sort((a, b) => a - b);
  return (values[1] + 0.05) / (values[0] + 0.05);
}
const surfaces = ["--paper", "--surface", "--surface-panel", "--surface-deep", "--surface-soft", "--selected-bg"];
for (const [theme, tokens] of Object.entries({ day, night })) {
  test(theme + ": ссылка перехода к содержимому читается на своей поверхности", () => {
    const link = rule(".skip-link");
    assert.ok(contrast(link.color, link.background, tokens) >= 4.5);
    assert.ok(contrast(tokens["--olive"], link.background, tokens) >= 3);
  });
  test(theme + ": основной текст и подсказки читаются на поверхностях", () => {
    for (const ink of ["--ink", "--muted", "--ink-muted"]) for (const surface of surfaces) {
      assert.ok(contrast(tokens[ink], tokens[surface], tokens) >= 4.5, ink + "/" + surface);
    }
    for (const selector of [".login-prompt", ".auth-switch button", ".modal-footnote"]) for (const surface of surfaces) {
      assert.ok(contrast(rule(selector).color, tokens[surface], tokens) >= 4.5, selector + "/" + surface);
    }
  });
  test(theme + ": сообщения и закрытие уведомления читаются", () => {
    const toast = rule(".toast");
    const errorToast = { ...toast, ...rule(".toast-error") };
    const authError = rule(".auth-message-error");
    for (const pair of [toast, errorToast, authError]) {
      assert.ok(contrast(pair.color, pair.background, tokens) >= 4.5);
    }
    assert.equal(rule(".toast button").color, "inherit");
    assert.equal(rule('.page-shell[data-theme="night"] .toast').color, undefined);
  });
  test(theme + ": у полей видимая граница и у кнопок читаемый текст", () => {
    assert.ok(contrast(tokens["--input-border"], tokens["--surface"], tokens) >= 3);
    assert.ok(contrast(tokens["--white"], tokens["--button-dark"], tokens) >= 4.5);
  });
}
test("Локальная кириллица, согласованная гарнитура и размеры текста", () => {
  assert.match(css, /font-display:\s*swap/);
  assert.match(day["--font"], /"PT Serif"/);
  assert.equal(day["--font-ui"], "var(--font)");
  assert.doesNotMatch(css, /fonts\.googleapis\.com|fonts\.gstatic\.com/);
  for (const [, size] of css.matchAll(/font-size:\s*(\d+(?:\.\d+)?)px/g)) assert.ok(Number(size) >= 14);
  assert.match(css, /prefers-reduced-motion:\s*reduce/);
});
