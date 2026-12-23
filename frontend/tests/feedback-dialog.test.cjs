const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

class ApiError extends Error {
  constructor(message, status, code = "") { super(message); this.status = status; this.code = code; }
}

function load(filename, dependencies, globals = {}) {
  const source = readFileSync(path.join(__dirname, "../app", filename), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const exports = {};
  vm.runInNewContext(compiled, { exports, Error, AbortController, TextEncoder, ...globals,
    require(name) {
      if (Object.hasOwn(dependencies, name)) return dependencies[name];
      if (name === "react/jsx-runtime") return require(name);
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  return exports;
}
const data = load("feedback-data.ts", {});
const plain = (value) => JSON.parse(JSON.stringify(value));
function walk(value) {
  if (Array.isArray(value)) return value.flatMap(walk);
  return React.isValidElement(value) ? [value, ...walk(value.props.children)] : [];
}
function text(value) {
  if (value == null || typeof value === "boolean") return "";
  if (Array.isArray(value)) return value.map(text).join("");
  return React.isValidElement(value) ? text(value.props.children) : String(value);
}

const CONTEXT = {
  input: { products_text: "рис, томат", equipment: ["кастрюля"], difficulty_min: 1, difficulty_max: 4, ai_review_enabled: false },
  requestId: "synthetic-request-12",
  errorCode: "RECIPE_REJECTED",
  status: 422,
  occurredAt: "2026-12-20T01:02:03.000Z",
};

// Синтетический цикл hooks проверяет обработчики, не управляет браузером.
function harness(options = {}) {
  const calls = [], slots = [], pending = new Map(), dialogEvents = [], focusEvents = [];
  let props = { onClose: () => { closed++; }, ...options };
  let closed = 0, restored = 0, successFocus = 0, writes = 0, cursor = 0, dirty = false, tree;
  const before = { isConnected: true, focus() { restored++; focusEvents.push("opener"); } };
  const fallback = { isConnected: true, focus() { focusEvents.push("main"); } };
  const changed = (a, b) => !a || !b || a.length !== b.length || a.some((value, i) => !Object.is(value, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const index = cursor++;
      const slot = slots[index] || (slots[index] = { value: typeof initial === "function" ? initial() : initial });
      return [slot.value, (update) => {
        const value = typeof update === "function" ? update(slot.value) : update;
        if (!Object.is(value, slot.value)) { slot.value = value; dirty = true; writes++; }
      }];
    },
    useRef(initial) {
      const index = cursor++;
      return (slots[index] || (slots[index] = { ref: { current: initial } })).ref;
    },
    useId() { return "test-" + cursor++; },
    useEffect(effect, deps) {
      const index = cursor++, slot = slots[index] || (slots[index] = {});
      if (changed(slot.deps, deps)) { slot.deps = deps; pending.set(index, effect); }
    },
  };
  const dialog = {
    open: false,
    showModal() { dialogEvents.push("showModal"); this.open = true; },
    close() {
      dialogEvents.push("close"); this.open = false;
      walk(tree).find((node) => node.type === "dialog")?.props.onClose();
    },
  };
  const Component = load("FeedbackDialog.tsx", {
    react: hooks, "./feedback-data": data,
    "./api": { ApiError, api(url, init, token) {
      let resolve, reject;
      const promise = new Promise((done, fail) => { resolve = done; reject = fail; });
      calls.push({ url, init, token, resolve, reject });
      return promise;
    } },
  }, { document: { activeElement: before, getElementById(id) {
    assert.equal(id, "workspace-main"); return options.noFallback ? null : fallback;
  } } }).default;

  function render() {
    cursor = 0; dirty = false; tree = Component(props);
    for (const node of walk(tree)) {
      const ref = Object.getOwnPropertyDescriptor(node.props, "ref")?.value
        || Object.getOwnPropertyDescriptor(node, "ref")?.value;
      if (ref && typeof ref === "object") ref.current = node.type === "dialog"
        ? dialog : { focus() { successFocus++; } };
    }
    return tree;
  }
  async function settle() {
    let idle = 0;
    for (let turn = 0; turn < 50; turn++) {
      let work = false;
      if (dirty || !tree) { render(); work = true; }
      if (pending.size) {
        const effects = [...pending.entries()]; pending.clear(); work = true;
        for (const [index, effect] of effects) { slots[index].cleanup?.(); slots[index].cleanup = effect(); }
      }
      await Promise.resolve();
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 4) return;
    }
    assert.fail("Цикл render/effect не завершился");
  }
  const h = {
    calls, dialog, dialogEvents, focusEvents, opener: before, fallback, render, settle,
    get closed() { return closed; }, get restored() { return restored; },
    get writes() { return writes; }, get successFocus() { return successFocus; },
    nodes: () => walk(tree), html: () => renderToStaticMarkup(tree),
    button(label) {
      const node = walk(tree).find((node) => node.type === "button" && text(node) === label);
      assert.ok(node, "Нет кнопки: " + label); return node;
    },
    async click(label) {
      const node = h.button(label); assert.ok(!node.props.disabled);
      node.props.onClick?.(); await settle();
    },
    async changeComment(value) {
      const node = walk(tree).find((node) => node.type === "textarea"); assert.ok(node);
      node.props.onChange({ target: { value } }); await settle();
    },
    async attach(value) {
      const node = walk(tree).find((node) => node.type === "input" && node.props.type === "checkbox"); assert.ok(node);
      node.props.onChange({ target: { checked: value } }); await settle();
    },
    async kind(value) {
      const node = walk(tree).find((node) => node.type === "input" && node.props.type === "radio" && node.props.value === value);
      assert.ok(node); node.props.onChange(); await settle();
    },
    async submit() {
      const form = walk(tree).find((node) => node.type === "form"); assert.ok(form);
      void form.props.onSubmit({ preventDefault() {} }); await settle();
    },
    async cancel() {
      let prevented = false;
      walk(tree).find((node) => node.type === "dialog").props.onCancel({ preventDefault() { prevented = true; } });
      assert.equal(prevented, true); await settle();
    },
    async resolve(index, value) { calls[index].resolve(value); await settle(); },
    async reject(index, error) { calls[index].reject(error); await settle(); },
    async update(value) { props = { ...props, ...value }; render(); await settle(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
  render(); return h;
}
async function ready(options) { const h = harness(options); await h.settle(); return h; }

test("SSR не читает DOM, не отправляет обращение и не показывает ввод или секретные поля", () => {
  const Component = load("FeedbackDialog.tsx", {
    react: React, "./feedback-data": data, "./api": { ApiError, api: () => assert.fail("SSR API") },
  }).default;
  const html = renderToStaticMarkup(React.createElement(Component, {
    onClose: () => assert.fail("SSR close"), token: "SYNTHETIC_AUTH_ONLY",
    context: { input: { products_text: "PRIVATE_INPUT", email: "PRIVATE_EMAIL", password: "PRIVATE_PASSWORD" } },
  }));
  assert.match(html, /Обратная связь|Тип обращения|Комментарий/);
  assert.doesNotMatch(html, /PRIVATE_INPUT|PRIVATE_EMAIL|PRIVATE_PASSWORD|SYNTHETIC_AUTH_ONLY|<pre/);
});

test("Native dialog открывается; отмена и Escape не отправляют запрос и возвращают фокус", async () => {
  for (const action of ["cancel", "button", "native"]) {
    const h = await ready();
    assert.deepEqual(h.dialogEvents, ["showModal"]);
    assert.equal(h.dialog.open, true);
    assert.match(h.html(), /aria-modal="true"|aria-labelledby=/);
    if (action === "cancel") await h.cancel();
    else if (action === "button") await h.click("Отмена");
    else { h.dialog.close(); await h.settle(); }
    assert.equal(h.calls.length, 0); assert.equal(h.closed, 1); assert.equal(h.restored, 1);
    h.unmount(); assert.equal(h.restored, 1);
  }
});

test("При исчезнувшей кнопке фокус возвращается в основную область ровно один раз", async () => {
  for (const action of ["cancel", "button", "native", "unmount", "session"]) {
    const h = await ready({ context: CONTEXT, token: "synthetic-owner-a" });
    await h.changeComment("Не получилось отправить рецепт"); await h.submit();
    h.opener.isConnected = false;
    if (action === "cancel") await h.cancel();
    else if (action === "button") await h.click("Отмена");
    else if (action === "native") { h.dialog.close(); await h.settle(); }
    else if (action === "session") await h.update({ token: "synthetic-owner-b" });
    else h.unmount();
    assert.deepEqual(h.focusEvents, ["main"]);
    assert.equal(h.restored, 0);
    assert.equal(h.closed, action === "unmount" ? 0 : 1);
    assert.equal(h.calls[0].init.signal.aborted, true);
    const before = h.writes;
    await h.resolve(0, { id: 45, status: "received" });
    assert.equal(h.writes, before);
    h.unmount();
    assert.deepEqual(h.focusEvents, ["main"]);
  }
});

test("При удалённой странице не фокусируются отсутствующие элементы и закрытие безопасно", async () => {
  for (const noFallback of [false, true]) {
    const h = await ready({ noFallback });
    h.opener.isConnected = false; h.fallback.isConnected = false;
    await h.cancel(); h.unmount();
    assert.deepEqual(h.focusEvents, []);
    assert.equal(h.closed, 1);
    assert.equal(h.calls.length, 0);
  }
});

test("Комментарий из пробелов не отправляется; слишком длинный текст тоже отклоняется", async () => {
  for (const value of [" \n\t ", "x".repeat(2001)]) {
    const h = await ready(); await h.changeComment(value); await h.submit();
    assert.equal(h.calls.length, 0); assert.equal(h.button("Отправить").props.disabled, true);
    assert.match(h.html(), value.length > 2000 ? /до 2000 символов/ : /Напишите комментарий/); h.unmount();
  }
});

test("Без галочки отправляются только комментарий и допустимая техническая связь", async () => {
  const h = await ready({ context: CONTEXT, token: "synthetic-session-only" });
  assert.equal(h.nodes().find((node) => node.props.type === "checkbox").props.checked, false);
  assert.equal(h.nodes().some((node) => node.type === "pre"), false);
  await h.changeComment("  Хорошая идея  "); await h.submit();
  assert.equal(h.calls.length, 1); const call = h.calls[0];
  assert.equal(call.url, "/api/feedback"); assert.equal(call.init.method, "POST");
  assert.equal(call.token, "synthetic-session-only");
  assert.deepEqual(JSON.parse(call.init.body), {
    kind: "feedback", comment: "Хорошая идея", request_id: CONTEXT.requestId,
    error_code: CONTEXT.errorCode, http_status: 422, occurred_at: CONTEXT.occurredAt,
  });
  assert.equal(call.init.body.includes("synthetic-session-only"), false); h.unmount();
});

test("Явная галочка показывает и прикладывает один снимок только разрешённых полей", async () => {
  const context = plain(CONTEXT);
  Object.assign(context.input, {
    email: "PRIVATE_EMAIL", password: "PRIVATE_PASSWORD", access_token: "PRIVATE_TOKEN",
    profile: { preferences: ["PRIVATE_PROFILE"] }, headers: { Authorization: "PRIVATE_BEARER" },
    conditions: ["PRIVATE_CONDITION"], medications: ["PRIVATE_MEDICATION"],
    recipe: { title: "PRIVATE_RECIPE" }, source: { products_text: "PRIVATE_NESTED" },
  });
  const h = await ready({ context });
  await h.kind("problem"); await h.changeComment("Ошибка подбора"); await h.attach(true);
  assert.match(h.html(), /рис, томат/);
  assert.doesNotMatch(h.html(), /PRIVATE_/);
  context.input.products_text = "LATER_INPUT"; context.input.equipment.push("LATER_EQUIPMENT");
  await h.update({ context: { input: { products_text: "OTHER_CONTEXT" } } });
  await h.submit();
  const body = JSON.parse(h.calls[0].init.body);
  assert.equal(body.kind, "problem"); assert.deepEqual(body.input, CONTEXT.input);
  assert.doesNotMatch(h.calls[0].init.body, /PRIVATE_|LATER_|OTHER_CONTEXT/); h.unmount();
});

test("Снятая перед отправкой галочка убирает превью и input из JSON", async () => {
  const h = await ready({ context: CONTEXT });
  await h.attach(true); await h.attach(false); await h.changeComment("Комментарий"); await h.submit();
  assert.equal(h.nodes().some((node) => node.type === "pre"), false);
  assert.equal(Object.hasOwn(JSON.parse(h.calls[0].init.body), "input"), false); h.unmount();
});

test("Два submit до render отправляют один запрос; pending закрывает редактирование", async () => {
  const h = await ready({ context: CONTEXT }); await h.changeComment("Комментарий");
  const submit = h.nodes().find((node) => node.type === "form").props.onSubmit;
  void submit({ preventDefault() {} }); void submit({ preventDefault() {} }); await h.settle();
  assert.equal(h.calls.length, 1);
  assert.equal(h.nodes().find((node) => node.type === "textarea").props.disabled, true);
  assert.equal(h.button("Отправляем…").props.disabled, true); h.unmount();
});

test("Успех показывает номер; поздний старый обработчик не отправляет второе обращение", async () => {
  const h = await ready(); await h.changeComment("Спасибо");
  const stale = h.nodes().find((node) => node.type === "form").props.onSubmit;
  await h.submit(); await h.resolve(0, { id: 41, status: "received" });
  assert.match(h.html(), /Обращение № 41 принято/);
  assert.equal(h.nodes().some((node) => node.type === "form"), false);
  assert.ok(h.successFocus > 0);
  void stale({ preventDefault() {} }); await h.settle(); assert.equal(h.calls.length, 1);
  await h.click("Готово"); assert.equal(h.closed, 1); assert.equal(h.restored, 1); h.unmount();
});

test("ApiError и повтор сохраняют комментарий, галочку и точный payload", async () => {
  const h = await ready({ context: CONTEXT }); await h.changeComment("Не получился рецепт"); await h.attach(true);
  await h.submit(); const original = h.calls[0].init.body;
  await h.reject(0, new ApiError("PRIVATE_SERVER_DETAIL", 503));
  assert.doesNotMatch(h.html(), /PRIVATE_SERVER_DETAIL/);
  assert.match(h.html(), /Не удалось подтвердить отправку/);
  assert.equal(h.nodes().find((node) => node.type === "textarea").props.value, "Не получился рецепт");
  assert.equal(h.nodes().find((node) => node.props.type === "checkbox").props.checked, true);
  await h.submit(); assert.equal(h.calls[1].init.body, original); h.unmount();
});

test("Закрытие и unmount прерывают ожидание; поздние success/error не пишут состояние", async () => {
  for (const action of ["cancel", "unmount"]) for (const failure of [false, true]) {
    const h = await ready(); await h.changeComment("Комментарий"); await h.submit();
    if (action === "cancel") await h.cancel(); else h.unmount();
    assert.equal(h.calls[0].init.signal.aborted, true);
    const before = h.writes;
    if (failure) h.calls[0].reject(new ApiError("PRIVATE_LATE_ERROR", 401));
    else h.calls[0].resolve({ id: 42, status: "received" });
    await h.settle(); assert.equal(h.writes, before); assert.equal(h.calls.length, 1); h.unmount();
  }
});

test("Смена токена сразу скрывает прежний ввод и закрывает диалог без позднего результата", async () => {
  const h = await ready({ context: CONTEXT, token: "synthetic-owner-a" });
  await h.attach(true); await h.changeComment("Комментарий"); await h.submit();
  await h.update({ token: "synthetic-owner-b" });
  assert.equal(h.closed, 1); assert.equal(h.calls[0].init.signal.aborted, true);
  assert.doesNotMatch(h.html(), /рис, томат/);
  const before = h.writes; await h.resolve(0, { id: 43, status: "received" });
  assert.equal(h.writes, before); h.unmount();
});

test("Некорректное подтверждение не показывает успех и оставляет текст для повтора", async () => {
  for (const response of [{ id: 0, status: "received" }, { id: 44, status: "other" }, { id: "44", status: "received" }]) {
    const h = await ready(); await h.changeComment("Комментарий"); await h.submit(); await h.resolve(0, response);
    assert.doesNotMatch(h.html(), /Обращение №/);
    assert.equal(h.nodes().find((node) => node.type === "textarea").props.value, "Комментарий");
    assert.equal(h.button("Отправить").props.disabled, false); h.unmount();
  }
});

test("Чистая валидация отбрасывает неверные metadata и не смешивает HTTP со статусом сети", () => {
  assert.deepEqual(plain(data.feedbackPayload("problem", " Текст ", false, {
    input: { products_text: "рис" }, status: 0, requestId: "bad id", errorCode: "bad/code", occurredAt: "not-an-iso",
  })), { kind: "problem", comment: "Текст" });
  for (const status of [-1, 0, 99, 600, 422.5]) assert.equal(data.feedbackSnapshot({ status }).status, undefined);
  for (const status of [100, 422, 599]) assert.equal(data.feedbackSnapshot({ status }).status, status);
  assert.throws(() => data.feedbackPayload("unexpected", "Текст", false), /тип обращения/);
});

test("Вложение ограничено явными строками/списками, без произвольных вложенных объектов", () => {
  assert.equal(data.feedbackInput({ email: "PRIVATE_EMAIL", profile: { password: "PRIVATE_SECRET" } }), undefined);
  const input = plain(data.feedbackInput({
    products_text: "x".repeat(4001), products: ["рис", { email: "PRIVATE_EMAIL" }],
    difficulty_min: true, difficulty_max: 7, ai_review_enabled: false,
    truncated_fields: ["password", "products_text"], instruction: "Нарезать крупнее",
    source: { description: "PRIVATE_NESTED" },
  }));
  assert.equal(input.products_text.length, 4000); assert.deepEqual(input.products, ["рис"]);
  assert.equal(input.ai_review_enabled, false); assert.equal(input.instruction, "Нарезать крупнее");
  assert.equal(Object.hasOwn(input, "difficulty_min"), false); assert.equal(Object.hasOwn(input, "difficulty_max"), false);
  assert.deepEqual(input.truncated_fields, ["products", "products_text"]);
  assert.doesNotMatch(JSON.stringify(input), /PRIVATE_|password/);
});


test("Вложение ограничено 16KiB UTF8, с целыми Unicode символами и явной потерей", () => {
  const snapshot = data.feedbackSnapshot({input: {
    products_text: "🍲".repeat(4000), description: "Ю".repeat(1000), request_context: "Я".repeat(1000),
    products: Array.from({length:40}, () => "А".repeat(100)),
    preferences: Array.from({length:30}, () => "Б".repeat(100)),
    exclusions: Array.from({length:30}, () => "В".repeat(100)),
    equipment: Array.from({length:12}, () => "Г".repeat(80)),
  }});
  assert.ok(new TextEncoder().encode(JSON.stringify(snapshot.input)).length <= 16384);
  assert.ok(snapshot.input.truncated_fields.length > 0);
  assert.doesNotMatch(JSON.stringify(snapshot.input), /\\ud[89ab][0-9a-f]{2}(?!\\ud[cdef])/i);
});
test("Лимиты списков вложения совпадают с текущими полями формы", () => {
  const input = data.feedbackSnapshot({input: {preferences: Array(50).fill("рис"), equipment:Array(50).fill("кастрюля")}}).input;
  assert.equal(input.preferences.length,30);
  assert.equal(input.equipment.length,12);
});

test("Переход из ошибки выбирает проблему, обычное открытие оставляет отзыв", async () => {
  for (const initialKind of [undefined, "feedback", "problem"]) {
    const h = await ready({ context: CONTEXT, initialKind });
    const selected = h.nodes().find((node) => node.props.type === "radio" && node.props.checked);
    assert.equal(selected.props.value, initialKind || "feedback");
    assert.equal(h.nodes().find((node) => node.props.type === "checkbox").props.checked, false);
    await h.changeComment("Комментарий"); await h.submit();
    assert.equal(JSON.parse(h.calls[0].init.body).kind, initialKind || "feedback");
    assert.equal(Object.hasOwn(JSON.parse(h.calls[0].init.body), "input"), false); h.unmount();
  }
});

test("Превью имеет русские подписи, сохраняет переносы и доступно с клавиатуры", async () => {
  const h = await ready({ context: { ...CONTEXT, input: { ...CONTEXT.input, description: "Мягкий вкус\nНа двоих" } } });
  assert.doesNotMatch(h.html(), /Мягкий вкус/);
  await h.attach(true);
  const preview = h.nodes().find((node) => node.type === "dl");
  assert.equal(preview.props.tabIndex, 0);
  assert.equal(preview.props["aria-label"], "Ввод, который будет приложен");
  const labels = h.nodes().filter((node) => node.type === "dt").map(text);
  assert.ok(labels.includes("Продукты")); assert.ok(labels.includes("Пожелания к рецепту"));
  assert.ok(labels.includes("Дополнительная ИИ-проверка"));
  const values = h.nodes().filter((node) => node.type === "dd").map(text);
  assert.ok(values.includes("Мягкий вкус\nНа двоих")); assert.ok(values.includes("Выключена"));
  assert.match(h.html(), /synthetic-request-12/);
  assert.doesNotMatch(h.html(), /products_text|difficulty_min|ai_review_enabled|<pre/);
  await h.attach(false); assert.equal(h.nodes().some((node) => node.type === "dl"), false); h.unmount();
});

test("Превью показывает сокращения и пустые значения, неизвестные поля не раскрывает", () => {
  const rows = plain(data.feedbackPreview({ products_text: "", equipment: [], difficulty_min: 1,
    ai_review_enabled: false, instruction: "A".repeat(1001), email: "PRIVATE_EMAIL", profile: "PRIVATE_PROFILE",
    truncated_fields: ["products_text", "email"],
  }));
  assert.deepEqual(rows.find((row) => row.label === "Продукты"), { label: "Продукты", value: "Не указано" });
  assert.equal(rows.find((row) => row.label === "Посуда и техника").value, "Не указано");
  assert.equal(rows.find((row) => row.label === "Сложность — от").value, "1");
  assert.equal(rows.find((row) => row.label === "Дополнительная ИИ-проверка").value, "Выключена");
  const warning = rows.find((row) => row.label === "Сокращено из-за ограничения размера");
  assert.match(warning.value, /Продукты|Что изменить в рецепте/);
  assert.doesNotMatch(JSON.stringify(rows), /PRIVATE_|email|profile|truncated_fields/);
});


test("Личная история доступна из подтверждённой отправки аккаунта и закрывает окно один раз", async () => {
  let visited = 0;
  const h = await ready({ token: "owner-a", onViewReports: () => { visited++; } });
  assert.doesNotMatch(h.html(), /Мои обращения/);
  await h.changeComment("Синтетическое сообщение"); await h.submit();
  assert.doesNotMatch(h.html(), /Мои обращения/);
  await h.resolve(0, { id: 21, status: "received" });
  const action = h.button("Мои обращения").props.onClick;
  await h.click("Мои обращения");
  assert.equal(visited, 1); assert.equal(h.closed, 1); assert.equal(h.restored, 1);
  assert.equal(h.calls.length, 1); action(); await h.settle(); assert.equal(visited, 1); h.unmount();
});

test("Гостевая квитанция не обещает личную историю даже при переданном callback", async () => {
  let visited = 0;
  const h = await ready({ onViewReports: () => { visited++; } });
  await h.changeComment("Сообщение гостя"); await h.submit(); await h.resolve(0, { id: 22, status: "received" });
  assert.match(h.html(), /Обращение № 22 принято/); assert.doesNotMatch(h.html(), /Мои обращения/);
  await h.click("Готово"); assert.equal(visited, 0); h.unmount();
});

test("Переход из квитанции использует актуальный callback и не действует после смены сессии", async () => {
  let oldVisits = 0, newVisits = 0;
  const h = await ready({ token: "owner-a", onViewReports: () => { oldVisits++; } });
  await h.changeComment("Замечание"); await h.submit(); await h.resolve(0, { id: 23, status: "received" });
  const action = h.button("Мои обращения").props.onClick;
  await h.update({ onViewReports: () => { newVisits++; } }); action(); await h.settle();
  assert.equal(oldVisits, 0); assert.equal(newVisits, 1); h.unmount();
  const other = await ready({ token: "owner-a", onViewReports: () => { oldVisits++; } });
  await other.changeComment("Замечание"); await other.submit(); await other.resolve(0, { id: 24, status: "received" });
  const stale = other.button("Мои обращения").props.onClick;
  await other.update({ token: "owner-b" }); stale(); await other.settle();
  assert.equal(oldVisits, 0); assert.equal(other.closed, 1); other.unmount();
});
