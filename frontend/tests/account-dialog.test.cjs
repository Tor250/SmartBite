const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const source = readFileSync(path.join(__dirname, "../app/AccountDialog.tsx"), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
} }).outputText;

// Модель DOM проверяет собственные обработчики. Нативный Tab-порядок проверяет браузер.
function harness(options = {}) {
  const slots = [], pending = [];
  let cursor = 0, tree, closeCalls = 0, newCloseCalls = 0, openCalls = 0, nativeCloses = 0;
  const focus = [];
  const document = { activeElement: null, getElementById(id) {
    assert.equal(id, "workspace-main"); return options.noFallback ? null : fallback;
  } };
  const opener = { isConnected: true, focus() { focus.push("opener"); document.activeElement = opener; } };
  const fallback = { isConnected: true, focus() { focus.push("main"); document.activeElement = fallback; } };
  const element = {
    open: false, isConnected: true,
    showModal() { assert.equal(this.open, false); this.open = true; openCalls++; document.activeElement = this; },
    close() { this.open = false; nativeCloses++; tree.props.onClose(); },
    getBoundingClientRect() { return { left: 100, top: 100, right: 500, bottom: 400 }; },
  };
  document.activeElement = opener;
  const hooks = { ...React,
    useRef(initial) { const i = cursor++; if (!slots[i]) slots[i] = { ref: { current: initial } }; return slots[i].ref; },
    useEffect(effect, deps) {
      const i = cursor++;
      if (!slots[i]) { slots[i] = { effect, deps }; pending.push(slots[i]); }
    },
  };
  const exports = {};
  vm.runInNewContext(compiled, { exports, document, require(name) {
    if (name === "react") return hooks;
    if (name === "react/jsx-runtime") return require(name);
    throw new Error("Неожиданный импорт: " + name);
  } });
  let onClose = () => { closeCalls++; };
  function render() {
    cursor = 0;
    tree = exports.default({ children: React.createElement("h2", { id: "account-title" }, "Вход"), onClose });
    tree.props.ref.current = element;
    while (pending.length) { const slot = pending.shift(); slot.cleanup = slot.effect(); }
  }
  render();
  return {
    get tree() { return tree; }, element, opener, fallback, focus,
    get closeCalls() { return closeCalls; }, get newCloseCalls() { return newCloseCalls; },
    get openCalls() { return openCalls; }, get nativeCloses() { return nativeCloses; },
    clickClose() { tree.props.children[0].props.onClick(); },
    escape() { let prevented = false; tree.props.onCancel({ preventDefault() { prevented = true; } }); return prevented; },
    mouse(x, y, child = false) { tree.props.onMouseDown({ target: child ? {} : element,
      currentTarget: element, clientX: x, clientY: y }); },
    updateClose() { onClose = () => { newCloseCalls++; }; render(); },
    strictReplay() { for (const slot of slots) if (slot.effect) { slot.cleanup?.(); slot.cleanup = slot.effect(); } },
    unmount() { element.isConnected = false; for (const slot of slots) slot.cleanup?.(); },
  };
}

test("Окно открывается showModal с доступным названием и не подменяет нативный Tab", () => {
  const h = harness();
  assert.equal(h.tree.type, "dialog");
  assert.equal(h.tree.props["aria-modal"], "true");
  assert.equal(h.tree.props["aria-labelledby"], "account-title");
  assert.equal(h.tree.props.tabIndex, -1);
  assert.equal(h.tree.props.open, undefined);
  assert.equal(h.tree.props.onKeyDown, undefined);
  assert.equal(h.openCalls, 1);
  assert.equal(h.element.open, true);
  h.unmount();
});

test("Escape закрывает один раз, возвращает фокус и не повторяет callback при close/cleanup", () => {
  const h = harness();
  assert.equal(h.escape(), true);
  assert.equal(h.closeCalls, 1);
  assert.equal(h.nativeCloses, 1);
  assert.deepEqual(h.focus, ["opener"]);
  h.tree.props.onClose(); h.clickClose(); h.unmount();
  assert.equal(h.closeCalls, 1);
  assert.deepEqual(h.focus, ["opener"]);
});

test("Нативное закрытие синхронизирует состояние родителя без повторного close", () => {
  const h = harness(); h.element.close();
  assert.equal(h.closeCalls, 1);
  assert.equal(h.nativeCloses, 1);
  assert.deepEqual(h.focus, ["opener"]);
  h.unmount();
});

test("Кнопка закрытия имеет тип button и использует последний callback без переоткрытия", () => {
  const h = harness(); h.updateClose();
  assert.equal(h.tree.props.children[0].props.type, "button");
  assert.match(h.tree.props.children[0].props["aria-label"], /Закрыть/);
  h.clickClose();
  assert.equal(h.closeCalls, 0); assert.equal(h.newCloseCalls, 1); assert.equal(h.openCalls, 1);
  h.unmount();
});

test("Нажатия внутри формы и на внутреннем отступе не закрывают окно", () => {
  const h = harness();
  for (const [x, y] of [[120, 120], [100, 100], [500, 400]]) h.mouse(x, y);
  h.mouse(1, 1, true);
  assert.equal(h.closeCalls, 0); assert.equal(h.element.open, true);
  h.unmount();
});

for (const [label, x, y] of [["слева", 50, 200], ["справа", 550, 200], ["сверху", 200, 50], ["снизу", 200, 450]]) {
  test(`Нажатие на фон ${label} закрывает окно и возвращает фокус`, () => {
    const h = harness(); h.mouse(x, y);
    assert.equal(h.closeCalls, 1); assert.deepEqual(h.focus, ["opener"]); h.unmount();
  });
}

test("При удалённой кнопке фокус возвращается в основную область страницы", () => {
  const h = harness(); h.opener.isConnected = false; h.clickClose();
  assert.deepEqual(h.focus, ["main"]); h.unmount();
});

test("При смене страницы не фокусируется удалённая область и не вызывается callback родителя", () => {
  const h = harness({ noFallback: true }); h.opener.isConnected = false; h.unmount();
  assert.deepEqual(h.focus, []); assert.equal(h.closeCalls, 0);
  h.escape(); h.clickClose(); assert.equal(h.closeCalls, 0);
});

test("StrictMode cleanup/setup не оставляет окно закрытым и не вызывает onClose", () => {
  const h = harness(); h.strictReplay();
  assert.equal(h.element.open, true); assert.equal(h.openCalls, 2);
  assert.equal(h.closeCalls, 0);
  h.tree.props.onClose(); assert.equal(h.closeCalls, 0); assert.equal(h.element.open, true);
  h.unmount(); assert.equal(h.closeCalls, 0); assert.equal(h.nativeCloses, 2);
});

test("SSR выводит закрытый dialog без модального DOM-побочного эффекта", () => {
  const exports = {};
  vm.runInNewContext(compiled, { exports, require(name) {
    if (name === "react" || name === "react/jsx-runtime") return require(name);
    throw new Error("Неожиданный импорт: " + name);
  } });
  const html = renderToStaticMarkup(React.createElement(exports.default, { onClose() {} },
    React.createElement("h2", { id: "account-title" }, "Вход")));
  assert.match(html, /<dialog/); assert.match(html, /aria-labelledby="account-title"/);
  assert.doesNotMatch(html, / open(?:=|\s|>)/);
});
