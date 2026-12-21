const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const source = readFileSync(path.join(__dirname, "../app/AccountAccess.tsx"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
class ApiError extends Error {
  constructor(message, status, code = "") { super(message); this.status = status; this.code = code; }
}
const email = "reader@example.test";
const password = "Synthetic recipe phrase 42!";
const session = { access_token: "synthetic-session", email };

function walk(value) {
  if (Array.isArray(value)) return value.flatMap(walk);
  if (!React.isValidElement(value)) return [];
  return [value, ...walk(value.props.children)];
}
function text(value) {
  if (Array.isArray(value)) return value.map(text).join("");
  if (React.isValidElement(value)) return text(value.props.children);
  return value == null ? "" : String(value);
}

// Синтетический цикл hooks проверяет настоящие обработчики компонента без DOM и браузера.
function harness(implementation, props = {}) {
  const hooks = [], pending = [], timers = new Map(), calls = [], authenticated = [];
  const focusLog = [], focusNodes = new Map();
  let cursor = 0, dirty = false, tree, address = props.email ?? email, timerID = 0;
  const fakeReact = {
    ...React,
    useState(initial) {
      const index = cursor++;
      if (!hooks[index]) hooks[index] = { value: typeof initial === "function" ? initial() : initial };
      return [hooks[index].value, (update) => {
        const next = typeof update === "function" ? update(hooks[index].value) : update;
        if (!Object.is(next, hooks[index].value)) { hooks[index].value = next; dirty = true; }
      }];
    },
    useRef(initial) {
      const index = cursor++;
      if (!hooks[index]) hooks[index] = { value: { current: initial } };
      return hooks[index].value;
    },
    useEffect(effect, dependencies) {
      const index = cursor++;
      const previous = hooks[index];
      if (!previous || !dependencies || dependencies.some((value, i) => !Object.is(value, previous.dependencies?.[i]))) {
        pending.push(() => {
          previous?.cleanup?.();
          hooks[index] = { dependencies, cleanup: effect() };
        });
      }
    },
  };
  const window = {
    setTimeout(callback) { const id = ++timerID; timers.set(id, callback); return id; },
    clearTimeout(id) { timers.delete(id); },
    get localStorage() { throw new Error("Пароль и код нельзя сохранять в storage"); },
    get sessionStorage() { throw new Error("Пароль и код нельзя сохранять в storage"); },
  };
  const values = {};
  vm.runInNewContext(compiled, {
    exports: values, Error, window,
    require(name) {
      if (name === "react") return fakeReact;
      if (name === "react/jsx-runtime") return require(name);
      if (name === "./api") return {
        ApiError,
        async api(url, init) {
          const body = JSON.parse(init.body);
          calls.push({ url, body });
          return implementation(url, body, calls.length);
        },
      };
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  const result = {
    calls, authenticated, focusLog,
    render() {
      let count = 0;
      do {
        dirty = false; cursor = 0; pending.length = 0;
        tree = values.default({
          email: address, initialVerification: props.initialVerification,
          onEmailChange(value) { address = value; dirty = true; },
          async onAuthenticated(value) { authenticated.push(value); },
        });
        for (const hook of hooks) if (hook?.value && typeof hook.value === "object" && "current" in hook.value
          && hook.value.current?.syntheticFocusTarget) hook.value.current = null;
        for (const node of walk(tree)) {
          if (node.type !== "input" || !node.props.ref) continue;
          const key = node.props.autoComplete;
          if (!focusNodes.has(key)) focusNodes.set(key, { syntheticFocusTarget: true, disabled: false,
            focus() { if (!this.disabled) focusLog.push(key); } });
          const target = focusNodes.get(key); target.disabled = !!node.props.disabled;
          node.props.ref.current = target;
        }
        for (const effect of pending.splice(0)) effect();
        assert.ok(++count < 12, "Цикл render/effect должен завершаться");
      } while (dirty);
      return tree;
    },
    nodes() { return walk(tree); },
    input(kind) {
      const node = result.nodes().find((node) => node.type === "input"
        && (kind === "code" ? node.props.autoComplete === "one-time-code" : node.props.type === kind));
      assert.ok(node, "Поле " + kind + " должно присутствовать");
      return node;
    },
    write(kind, value) {
      const node = result.input(kind);
      assert.ok(!node.props.disabled);
      node.props.onChange({ target: { value } });
      result.render();
    },
    button(label) {
      const node = result.nodes().find((node) => node.type === "button" && text(node) === label);
      assert.ok(node, "Кнопка " + label + " должна присутствовать");
      return node;
    },
    async click(label) {
      const node = result.button(label);
      assert.ok(!node.props.disabled, "Кнопка должна быть доступна: " + label);
      await node.props.onClick();
      result.render();
    },
    async submit() {
      await result.nodes().find((node) => node.type === "form").props.onSubmit({ preventDefault() {} });
      result.render();
    },
    html() { return renderToStaticMarkup(tree); },
    expireCooldown() {
      for (let i = 0; i < 60 && timers.size; i++) {
        const [id, callback] = timers.entries().next().value;
        timers.delete(id); callback(); result.render();
      }
    },
    setEmail(value) { address = value; result.render(); },
    unmount() { for (const hook of hooks) hook?.cleanup?.(); timers.clear(); },
  };
  result.render();
  return result;
}
async function register(h) {
  await h.click("Регистрация");
  h.write("password", password);
  await h.submit();
}
function assertCodeOnly(h) {
  assert.equal(h.nodes().filter((node) => node.type === "input").length, 1);
  assert.equal(h.input("code").props.required, true);
  assert.doesNotMatch(h.html(), /type="email"|type="password"|Synthetic recipe phrase/);
  assert.match(h.html(), /reader@example.test/);
  assert.ok(h.button("Назад"));
}

test("После регистрации показан только код; verify получает прежние адрес и пароль", async () => {
  const h = harness((url) => url.endsWith("/register")
    ? { email, message: "Введите код." } : session);
  await register(h);
  assertCodeOnly(h);
  h.write("code", "123456");
  await h.submit();
  assert.deepEqual(h.calls.map((call) => call.url), ["/api/auth/register", "/api/auth/email/verify"]);
  assert.deepEqual(h.calls[1].body, { email, code: "123456", password });
  assert.equal(h.authenticated[0], session);
  assert.equal(h.input("password").props.value, "");
});

test("Ошибка кода сохраняет шаг и секрет только в памяти для повторной попытки", async () => {
  const h = harness((url, _body, count) => {
    if (url.endsWith("/register")) return { email, message: "Введите код." };
    if (count === 2) throw new ApiError("Код неверен.", 400, "CODE_INVALID");
    return session;
  });
  await register(h);
  h.write("code", "123456"); await h.submit();
  assertCodeOnly(h);
  assert.match(h.html(), /Код неверен/);
  h.write("code", "654321"); await h.submit();
  assert.deepEqual(h.calls[2].body, { email, code: "654321", password });
  assert.equal(h.authenticated.length, 1);
});

test("Назад из регистрации очищает код и пароль; новый адрес начинает новую регистрацию", async () => {
  const h = harness((url, body) => ({ email: body.email, message: "Введите код." }));
  await register(h);
  h.write("code", "123456");
  await h.click("Назад");
  assert.equal(h.input("password").props.value, "");
  h.write("email", "other@example.test");
  h.write("password", "Other synthetic password 73!");
  await h.submit();
  assert.equal(h.calls[1].url, "/api/auth/register");
  assert.equal(h.calls[1].body.email, "other@example.test");
  assert.equal(h.input("code").props.value, "");
  assert.equal(h.calls.some((call) => call.url.endsWith("/email/verify")), false);
});

test("Вход по коду не требует почту и пароль повторно и отправляет только email/code", async () => {
  const h = harness((url) => url.endsWith("/request") ? { message: "Код отправлен." } : session);
  await h.click("Войти по коду из письма"); await h.submit();
  assertCodeOnly(h);
  h.write("code", "123456"); await h.submit();
  assert.deepEqual(h.calls[1], { url: "/api/auth/login/code/verify", body: { email, code: "123456" } });
});

test("Возврат из входа по коду требует нового запроса для исправленного адреса", async () => {
  const h = harness(() => ({ message: "Код отправлен." }));
  await h.click("Войти по коду из письма"); await h.submit();
  h.write("code", "123456"); await h.click("Назад");
  assert.match(h.html(), /Войти по коду/);
  h.write("email", "other@example.test"); await h.submit();
  assert.equal(h.calls[1].url, "/api/auth/login/code/request");
  assert.equal(h.calls[1].body.email, "other@example.test");
  assert.equal(h.input("code").props.value, "");
});

test("Сброс показывает код и новый пароль, адрес не запрашивается повторно", async () => {
  const h = harness((url) => ({ message: url.endsWith("/reset") ? "Пароль изменён." : "Код отправлен." }));
  await h.click("Забыли пароль?"); await h.submit();
  assert.equal(h.nodes().filter((node) => node.type === "input").length, 2);
  assert.doesNotMatch(h.html(), /type="email"/);
  assert.equal(h.input("password").props.autoComplete, "new-password");
  h.write("code", "123456"); h.write("password", password); await h.submit();
  assert.deepEqual(h.calls[1], { url: "/api/auth/password/reset", body: { email, code: "123456", password } });
  assert.equal(h.input("password").props.value, "");
  assert.match(h.html(), /Пароль изменён/);
});

test("Неподтверждённый вход удерживает введённый пароль, подтверждение показывает только код", async () => {
  const h = harness((url) => {
    if (url === "/api/auth/login") throw new ApiError("Подтвердите адрес.", 403, "EMAIL_NOT_VERIFIED");
    return url.endsWith("/request") ? { message: "Код отправлен." } : session;
  });
  h.write("password", password); await h.submit();
  assertCodeOnly(h);
  await h.click("Отправить код ещё раз");
  assert.deepEqual(h.calls[1], { url: "/api/auth/email/request", body: { email } });
  h.write("code", "123456"); await h.submit();
  assert.deepEqual(h.calls[2].body, { email, code: "123456", password });
});

test("Повторная отправка использует адрес шага и очищает прежний код после успеха", async () => {
  const h = harness((url) => ({ email, message: url.endsWith("/register") ? "Введите код." : "Новый код отправлен." }));
  await register(h);
  h.write("code", "123456");
  h.expireCooldown();
  await h.click("Отправить код ещё раз");
  assert.deepEqual(h.calls[1], { url: "/api/auth/email/request", body: { email } });
  assert.equal(h.input("code").props.value, "");
  assert.equal(h.button("Повторная отправка через 60 с").props.disabled, true);
});

test("429 при повторной отправке сохраняет возможность проверить прежний код", async () => {
  const h = harness((url) => {
    if (url.endsWith("/register")) return { email, message: "Введите код." };
    if (url.endsWith("/request")) throw new ApiError("Повторите через минуту.", 429, "CODE_RATE_LIMITED");
    return session;
  });
  await register(h); h.write("code", "123456"); h.expireCooldown();
  await h.click("Отправить код ещё раз");
  assert.match(h.html(), /Повторите через минуту/);
  assert.equal(h.button("Повторная отправка через 60 с").props.disabled, true);
  assert.equal(h.button("Подтвердить и войти").props.disabled, false);
  await h.submit();
  assert.equal(h.authenticated.length, 1);
});

test("429 запроса кода не переводит на невыполнимый шаг; повтор имеет cooldown", async () => {
  const h = harness(() => { throw new ApiError("Слишком часто.", 429); });
  await h.click("Войти по коду из письма"); await h.submit();
  assert.match(h.html(), /Слишком часто/);
  assert.equal(h.input("email").props.value, email);
  assert.equal(h.nodes().some((node) => node.type === "input" && node.props.autoComplete === "one-time-code"), false);
  assert.equal(h.button("Повторная попытка через 60 с").props.disabled, true);
  await h.submit(); assert.equal(h.calls.length, 1);
});

test("initialVerification без секрета возвращает к понятному входу, а не скрытому required", () => {
  const h = harness(() => { throw new Error("Не должно быть запроса"); }, { email: "", initialVerification: true });
  assert.equal(h.input("email").props.required, true);
  assert.equal(h.input("password").props.required, true);
  assert.match(h.html(), /Введите адрес и пароль для входа/);
  assert.doesNotMatch(h.html(), /one-time-code/);
  assert.equal(h.calls.length, 0);
});

test("Смена режима и внешняя смена адреса обнуляют прежний код и секрет", async () => {
  const h = harness((_url, body) => ({ email: body.email, message: "Введите код." }));
  await register(h); h.write("code", "123456");
  h.setEmail("other@example.test");
  assert.equal(h.input("email").props.value, "other@example.test");
  assert.equal(h.input("password").props.value, "");
  assert.match(h.html(), /Адрес изменён/);
  await h.click("Войти");
  assert.equal(h.input("password").props.value, "");
  assert.equal(h.calls.length, 1);
});

test("Незавершённый запрос после закрытия не возвращает секрет и не авторизует", async () => {
  let resolve;
  const response = new Promise((done) => { resolve = done; });
  const h = harness(() => response);
  h.write("password", password);
  const pending = h.submit();
  h.render(); h.unmount();
  resolve(session); await pending;
  assert.equal(h.authenticated.length, 0);
});

test("Успешная регистрация связывает код с нормализованным серверным адресом", async () => {
  const h = harness((url) => url.endsWith("/register") ? { email, message: "Введите код." } : session,
    { email: " Reader@Example.Test " });
  await register(h); assertCodeOnly(h);
  h.write("code", "123456"); await h.submit();
  assert.deepEqual(h.calls[1].body, { email, code: "123456", password });
});


test("Смена шага переводит фокус к адресу или коду; ввод текста и отсчёт не перехватывают фокус", async () => {
  const h = harness(async (url) => url === "/api/auth/register" ? { email, message: "Код отправлен" } : { message: "Повторно" });
  assert.deepEqual(h.focusLog, ["email"]);
  await register(h);
  assert.equal(h.focusLog.at(-1), "one-time-code");
  assert.equal(h.input("code").props.autoFocus, true);
  assert.equal(h.input("code").props["aria-describedby"], "account-step-note account-code-address");
  assert.match(h.html(), /id="account-step-note"/);
  assert.match(h.html(), /id="account-code-address"/);
  const count = h.focusLog.length;
  h.write("code", "123456"); h.expireCooldown();
  assert.equal(h.focusLog.length, count);
  await h.click("Отправить код ещё раз");
  assert.equal(h.focusLog.length, count + 1);
  assert.equal(h.focusLog.at(-1), "one-time-code");
  await h.click("Назад"); assert.equal(h.focusLog.at(-1), "email");
  assert.equal(h.input("email").props.autoFocus, true);
  h.unmount();
});

test("Неверный формат кода возвращает фокус в код без дополнительного API-запроса", async () => {
  const h = harness(async () => ({ email, message: "Код отправлен" }));
  await register(h); h.write("code", "123");
  const requests = h.calls.length, count = h.focusLog.length;
  await h.submit();
  assert.equal(h.calls.length, requests); assert.equal(h.focusLog.length, count + 1);
  assert.equal(h.focusLog.at(-1), "one-time-code");
  assert.match(h.html(), /role="alert"/); h.unmount();
});

test("Ожидание запроса помечено aria-busy и фокус нового шага ставится после включения поля", async () => {
  let finish;
  const h = harness(() => new Promise((resolve) => { finish = resolve; }));
  await h.click("Войти по коду из письма");
  const count = h.focusLog.length, pending = h.submit(); h.render();
  assert.equal(h.nodes().find((node) => node.type === "form").props["aria-busy"], true);
  assert.equal(h.input("email").props.disabled, true);
  assert.equal(h.focusLog.length, count);
  finish({ message: "Код отправлен" }); await pending;
  assert.equal(h.nodes().find((node) => node.type === "form").props["aria-busy"], false);
  assert.equal(h.input("code").props.disabled, false);
  assert.equal(h.focusLog.at(-1), "one-time-code"); h.unmount();
});

test("Обычная ошибка входа не переносит фокус повторно при завершении ожидания", async () => {
  const h = harness(async () => { throw new ApiError("Недоступно", 503); });
  h.write("password", password);
  const count = h.focusLog.length;
  await h.submit();
  assert.equal(h.focusLog.length, count);
  assert.match(h.html(), /role="alert"/); h.unmount();
});
