const assert = require("node:assert/strict");
const { readFileSync, existsSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const app = path.resolve(__dirname, "../app");
const cache = new Map();
const rendering = { pathname: "/", mode: "from_products", sharedResult: null, shared: false, stateIndex: 0 };
let networkCalls = 0;
const hooks = { ...React, useState(initial) {
  const index = rendering.stateIndex++;
  const value = rendering.shared && index === 0 ? rendering.sharedResult
    : initial === "from_products" ? rendering.mode : initial;
  return React.useState(value);
} };
const navigation = {
  usePathname: () => rendering.pathname,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ token: "synthetic-token" }),
  useRouter: () => ({ push() {}, replace() {}, refresh() {} }),
};

// В аннотацию попадают только закрытый класс, публичный путь/строка и имя синтетического сценария.
function scenario(name, body) {
  test(name, async () => {
    try { await body(); }
    catch (error) {
      try {
        const kinds = new Set(["AssertionError", "TypeError", "ReferenceError", "RangeError", "SyntaxError", "Error"]);
        const kind = kinds.has(error?.name) ? error.name : "Error";
        const stack = typeof error?.stack === "string" ? error.stack : "";
        const own = stack.match(/skip-navigation\.test\.cjs:(\d+):\d+/);
        let file = "frontend/tests/skip-navigation.test.cjs", line = own?.[1] || "1";
        const frame = stack.split("\n").find((value) => value.includes(app + path.sep));
        const location = frame?.split(app + path.sep)[1]?.match(/^(.+?\.(?:tsx|ts)):(\d+):\d+/);
        if (location && location[1].length <= 180 && /^[A-Za-z0-9_.()/\[\]-]+$/.test(location[1])) {
          file = "frontend/app/" + location[1]; line = location[2];
        }
        const symbols = ["TextEncoder", "TextDecoder", "Headers", "Request", "Response", "crypto", "window", "document", "navigator", "performance", "setInterval", "clearInterval"];
        const missing = symbols.find((value) => error?.message === value + " is not defined");
        const escape = (value) => value.replace(/%/g, "%25").replace(/\r/g, "%0D").replace(/\n/g, "%0A");
        console.error(`::error file=${file},line=${line},title=SSR ${kind}::${escape(name)}${missing ? " [missing=" + missing + "]" : ""}`);
      } catch {
        console.error("::error file=frontend/tests/skip-navigation.test.cjs::SSR_DIAGNOSTIC_UNAVAILABLE");
      }
      throw error;
    }
  });
}

// SSR проверяет настоящее дерево страниц; API и браузерные эффекты не запускаются.
function load(filename) {
  if (cache.has(filename)) return cache.get(filename).exports;
  const module = { exports: {} };
  cache.set(filename, module);
  const source = readFileSync(filename, "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  vm.runInNewContext(compiled, {
    module, exports: module.exports,
    process: { env: { NEXT_PUBLIC_API_URL: "", NODE_ENV: "test" } },
    URL, URLSearchParams, AbortController, setTimeout, clearTimeout,
    fetch() { networkCalls++; throw Error("Сеть запрещена в синтетическом SSR"); },
    require(name) {
      if (name === "react") return hooks;
      if (name === "react/jsx-runtime") return require(name);
      if (name === "next/navigation") return navigation;
      if (name === "next/link") return { __esModule: true, default({ href, children, prefetch, replace, scroll, ...attributes }) {
        return React.createElement("a", { ...attributes, href }, children);
      } };
      assert.ok(name.startsWith("."), "Неожиданный внешний импорт: " + name);
      const base = path.resolve(path.dirname(filename), name);
      assert.ok(base.startsWith(app + path.sep));
      const target = [base + ".ts", base + ".tsx", path.join(base, "index.ts")].find(existsSync);
      assert.ok(target, "Не найден модуль страницы: " + name);
      return load(target);
    },
  }, { filename });
  return module.exports;
}

function render(entry, pathname, options = {}) {
  Object.assign(rendering, { pathname, mode: "from_products", sharedResult: null,
    shared: entry === "shared/[token]/page.tsx", stateIndex: 0 }, options);
  const before = networkCalls;
  const html = renderToStaticMarkup(React.createElement(load(path.join(app, entry)).default));
  assert.equal(networkCalls, before);
  return html;
}

function checkLandmark(html, contentId) {
  const firstControl = html.match(/<(?:a|button|input|textarea|select)\b[^>]*>/)?.[0];
  assert.ok(firstControl);
  assert.match(firstControl, /class="skip-link"/);
  assert.ok(firstControl.includes(`href="#${contentId}"`));
  assert.match(html, />Перейти к содержимому<\/a>/);
  const mains = [...html.matchAll(/<main\b[^>]*>/g)];
  assert.equal(mains.length, 1, "На странице должна быть одна основная область");
  const target = mains[0][0];
  assert.ok(target.includes(`id="${contentId}"`));
  assert.match(target, /tabindex="-1"/);
  assert.equal((html.match(new RegExp(`id="${contentId}"`, "g")) || []).length, 1);
  const start = mains[0].index;
  const end = html.indexOf("</main>", start);
  assert.ok(html.indexOf("</header>") < start, "Переход должен пропускать шапку");
  assert.ok(end < html.indexOf("<footer"), "Общий подвал не входит в основную область");
  assert.doesNotMatch(html.slice(start, end), /aria-label="Основные разделы"/);
  const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map((match) => match[1]);
  assert.equal(new Set(ids).size, ids.length, "ID должны оставаться уникальными");
}

for (const pathname of ["/", "/favorites", "/history", "/profile", "/help", "/recipes/current", "/recipes/42"]) {
  scenario(pathname + ": первая ссылка ведёт за шапку в единственный main", () => {
    checkLandmark(render("Workspace.tsx", pathname), "workspace-main");
  });
}
scenario("MVP: переход к форме доступен до обхода шапки", () => {
  checkLandmark(render("mvp/page.tsx", "/mvp"), "mvp-main");
});

for (const [label, result] of [
  ["загрузка", null],
  ["ошибка", { token: "synthetic-token", attempt: 0, error: "Синтетическая ошибка" }],
  ["рецепт", { token: "synthetic-token", attempt: 0, recipe: {
    title: "Синтетический рецепт", estimated_difficulty: 2, preparation_time_minutes: 10,
    ingredients: [{ name: "рис", quantity: "100 г" }], steps: [{ instruction: "Сварите рис.", duration_minutes: 10 }],
    missing_products: [], warning: "Синтетическая проверка.",
  } }],
]) {
  scenario("Общая ссылка, " + label + ": цель перехода существует при любом состоянии", () => {
    checkLandmark(render("shared/[token]/page.tsx", "/shared/synthetic-token", { sharedResult: result }), "shared-main");
  });
}

for (const mode of ["from_products", "preferences"]) {
  scenario(mode + ": режимы остаются нативными кнопками с одним выбранным состоянием", () => {
    const html = render("Workspace.tsx", "/", { mode });
    const group = html.match(/<div\b(?=[^>]*role="group")(?=[^>]*aria-label="Способ подбора рецепта")[^>]*>([\s\S]*?)<\/div>/)?.[1];
    assert.ok(group);
    const buttons = [...group.matchAll(/<button\b[^>]*>/g)].map((match) => match[0]);
    assert.equal(buttons.length, 2);
    for (const button of buttons) {
      assert.match(button, /type="button"/);
      assert.doesNotMatch(button, /\brole=|aria-selected=|tabindex="-1"/);
    }
    assert.deepEqual(buttons.map((button) => button.match(/aria-pressed="(true|false)"/)[1]),
      mode === "from_products" ? ["true", "false"] : ["false", "true"]);
    assert.doesNotMatch(html, /role="tablist"|role="tab"/);
  });
}
