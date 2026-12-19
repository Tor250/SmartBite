const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

const source = readFileSync(path.join(__dirname, "../app/DifficultyRange.tsx"), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
}).outputText;
function load(hooks = React) {
  const exports = {};
  vm.runInNewContext(compiled, { exports, require(name) {
    if (name === "react") return hooks;
    if (name === "react/jsx-runtime") return require(name);
    throw new Error("Неожиданный импорт: " + name);
  } });
  return exports.default;
}
const Component = load();
function nodes(node) {
  if (Array.isArray(node)) return node.flatMap(nodes);
  if (!React.isValidElement(node)) return [];
  return [node, ...nodes(node.props.children)];
}
function harness(minimum = 1, maximum = 5) {
  let index = 0, props = { minimum, maximum }, tree;
  const slots = [], cleanups = [], calls = [], focuses = [], captures = new Set(), releases = [];
  const hooks = {
    ...React,
    useRef(initial) {
      const current = index++;
      if (!slots[current]) slots[current] = { current: initial };
      return slots[current];
    },
    useEffect(effect) {
      const current = index++;
      if (!slots[current]) {
        slots[current] = true;
        cleanups.push(effect());
      }
    },
  };
  const Controlled = load(hooks);
  const owner = {
    getBoundingClientRect() { return { left: 10, width: 400 }; },
    setPointerCapture(pointerId) { captures.add(pointerId); },
    hasPointerCapture(pointerId) { return captures.has(pointerId); },
    releasePointerCapture(pointerId) { captures.delete(pointerId); releases.push(pointerId); },
  };
  const render = (next = {}) => {
    props = { ...props, ...next };
    index = 0;
    tree = nodes(Controlled({ ...props, onChange(lower, upper) { calls.push([lower, upper]); } }));
    for (const input of tree.filter((node) => node.type === "input")) {
      input.props.ref.current = { focus() { focuses.push(input.props["aria-label"]); } };
    }
    return tree[0];
  };
  render();
  const event = (value, pointerId = 7, changes = {}) => ({
    currentTarget: owner, clientX: 10 + (value - 1) * 100, pointerId,
    isPrimary: true, button: 0, prevented: false,
    preventDefault() { this.prevented = true; }, ...changes,
  });
  const pointer = (kind, value, pointerId = 7, changes = {}) => {
    const current = event(value, pointerId, changes);
    tree[0].props[kind](current);
    return current;
  };
  const input = (side) => tree.find((node) => node.type === "input"
    && node.props["aria-label"] === (side === "minimum" ? "Минимальная сложность" : "Максимальная сложность"));
  const key = (side, value) => {
    const current = { key: value, prevented: false, preventDefault() { this.prevented = true; } };
    input(side).props.onKeyDown(current);
    return current;
  };
  return {
    calls, focuses, captures, releases, owner, render, input, key, pointer,
    apply() {
      if (calls.length) render({ minimum: calls.at(-1)[0], maximum: calls.at(-1)[1] });
    },
    unmount() { for (const cleanup of cleanups) if (cleanup) cleanup(); },
  };
}

test("SSR сохраняет две нативные доступные шкалы и привычные два бегунка", () => {
  const html = renderToStaticMarkup(React.createElement(Component, { minimum: 2, maximum: 4, onChange() {} }));
  assert.match(html, /aria-label="Минимальная сложность"/);
  assert.match(html, /aria-label="Максимальная сложность"/);
  assert.equal((html.match(/type="range"/g) || []).length, 2);
  assert.match(html, /range-thumb-min/);
  assert.match(html, /range-thumb-max/);
  assert.match(html, /--range-start:25%/);
  assert.match(html, /--range-end:75%/);
});

test("Компонент не изменяет настройки при первом и повторном рендере", () => {
  const h = harness(2, 4);
  h.render();
  h.render({ minimum: 3, maximum: 3 });
  assert.deepEqual(h.calls, []);
  h.unmount();
});

test("Обычный drag выбирает ближайший бегунок, удерживает pointer и ограничивает пересечение", () => {
  const h = harness(1, 5);
  h.pointer("onPointerDown", 1);
  assert.ok(h.captures.has(7));
  h.pointer("onPointerMove", 2);
  h.apply();
  h.pointer("onPointerMove", 3);
  h.apply();
  h.pointer("onPointerUp", 3);
  assert.deepEqual(h.calls, [[2, 5], [3, 5]]);
  assert.deepEqual(h.releases, [7]);
  h.pointer("onPointerDown", 5);
  h.pointer("onPointerMove", 2);
  assert.deepEqual(h.calls.at(-1), [3, 3]);
  h.pointer("onPointerUp", 2);
  assert.equal(h.captures.size, 0);
});

for (const value of [1, 3, 5]) {
  test("Совпавшие границы " + value + " раскрываются в обе допустимые стороны", () => {
    if (value > 1) {
      const left = harness(value, value);
      left.pointer("onPointerDown", value + 0.02);
      left.pointer("onPointerMove", value - 1);
      assert.deepEqual(left.calls.at(-1), [value - 1, value]);
      left.pointer("onPointerUp", value - 1);
      assert.equal(left.captures.size, 0);
    }
    if (value < 5) {
      const right = harness(value, value);
      right.pointer("onPointerDown", value - 0.02);
      right.pointer("onPointerMove", value + 1);
      assert.deepEqual(right.calls.at(-1), [value, value + 1]);
      right.pointer("onPointerUp", value + 1);
      assert.equal(right.captures.size, 0);
    }
  });
}

test("На крайних совпавших границах сначала неправильное направление не запирает вторую сторону", () => {
  const low = harness(1, 1);
  low.pointer("onPointerDown", 1);
  low.pointer("onPointerMove", -1);
  assert.deepEqual(low.calls, []);
  low.pointer("onPointerMove", 2);
  assert.deepEqual(low.calls, [[1, 2]]);
  low.unmount();
  const high = harness(5, 5);
  high.pointer("onPointerDown", 5);
  high.pointer("onPointerMove", 7);
  assert.deepEqual(high.calls, []);
  high.pointer("onPointerMove", 4);
  assert.deepEqual(high.calls, [[4, 5]]);
  high.unmount();
});

test("Keyboard меняет обе границы на 1, Home/End соблюдают другую границу", () => {
  const h = harness(3, 3);
  assert.equal(h.key("minimum", "ArrowLeft").prevented, true);
  assert.deepEqual(h.calls.at(-1), [2, 3]);
  h.apply();
  h.key("maximum", "ArrowRight");
  assert.deepEqual(h.calls.at(-1), [2, 4]);
  h.apply();
  h.key("minimum", "Home");
  assert.deepEqual(h.calls.at(-1), [1, 4]);
  h.apply();
  h.key("minimum", "End");
  assert.deepEqual(h.calls.at(-1), [4, 4]);
  h.apply();
  h.key("maximum", "End");
  assert.deepEqual(h.calls.at(-1), [4, 5]);
  h.apply();
  h.key("maximum", "Home");
  assert.deepEqual(h.calls.at(-1), [4, 4]);
  const count = h.calls.length;
  assert.equal(h.key("minimum", "Tab").prevented, false);
  assert.equal(h.calls.length, count);
});

test("Native change для доступных технологий соблюдает границы и отбрасывает NaN", () => {
  const h = harness(2, 4);
  h.input("minimum").props.onChange({ target: { value: "5" } });
  assert.deepEqual(h.calls, [[4, 4]]);
  h.apply();
  h.input("maximum").props.onChange({ target: { value: "2" } });
  assert.deepEqual(h.calls, [[4, 4]]);
  h.input("maximum").props.onChange({ target: { value: "ошибка" } });
  assert.deepEqual(h.calls, [[4, 4]]);
});

test("Повторные pointer/keyboard события до нового рендера используют последнее отправленное положение", () => {
  const h = harness(3, 5);
  h.key("minimum", "ArrowLeft");
  h.key("minimum", "ArrowLeft");
  assert.deepEqual(h.calls, [[2, 5], [1, 5]]);
  h.render({ minimum: 1, maximum: 5 });
  h.pointer("onPointerDown", 1);
  h.pointer("onPointerMove", 2);
  h.pointer("onPointerMove", 1);
  assert.deepEqual(h.calls.slice(-2), [[2, 5], [1, 5]]);
  h.unmount();
});

test("Свежие props после отказа или другого рендера используются без старого диапазона", () => {
  const h = harness(1, 5);
  h.render({ minimum: 3, maximum: 3 });
  h.pointer("onPointerDown", 3);
  h.pointer("onPointerMove", 4);
  assert.deepEqual(h.calls, [[3, 4]]);
  h.apply();
  h.pointer("onPointerUp", 4);
  h.render({ minimum: 2, maximum: 2 });
  h.key("minimum", "ArrowLeft");
  assert.deepEqual(h.calls.at(-1), [1, 2]);
  h.render({ minimum: 4, maximum: 5 });
  h.key("maximum", "ArrowDown");
  assert.deepEqual(h.calls.at(-1), [4, 4]);
});

test("Pointercancel и lostcapture заканчивают жест без поздних изменений", () => {
  for (const kind of ["onPointerCancel", "onLostPointerCapture"]) {
    const h = harness(1, 5);
    h.pointer("onPointerDown", 1);
    h.pointer("onPointerMove", 2);
    if (kind === "onLostPointerCapture") h.captures.delete(7);
    h.pointer(kind, 2);
    const count = h.calls.length;
    h.pointer("onPointerMove", 4);
    h.pointer("onPointerUp", 4);
    assert.equal(h.calls.length, count);
    assert.equal(h.captures.size, 0);
    h.unmount();
  }
});

test("Unmount освобождает только собственный capture, повторная очистка безопасна", () => {
  const h = harness(1, 5);
  h.pointer("onPointerDown", 1);
  h.unmount();
  h.unmount();
  assert.deepEqual(h.releases, [7]);
  assert.equal(h.captures.size, 0);
});

test("Чужой pointer, правая кнопка и второе касание не вмешиваются в активный жест", () => {
  const h = harness(1, 5);
  h.pointer("onPointerDown", 1, 2, { button: 2 });
  h.pointer("onPointerDown", 1, 3, { isPrimary: false });
  assert.equal(h.captures.size, 0);
  h.pointer("onPointerDown", 1, 7);
  h.pointer("onPointerMove", 4, 8);
  h.pointer("onPointerCancel", 1, 8);
  h.pointer("onPointerDown", 5, 8);
  assert.deepEqual(h.calls, []);
  assert.deepEqual(Array.from(h.captures), [7]);
  h.pointer("onPointerMove", 2, 7);
  assert.deepEqual(h.calls, [[2, 5]]);
  h.unmount();
});

test("Нулевой layout и отказ capture не запускают зависший жест", () => {
  const h = harness();
  h.owner.getBoundingClientRect = () => ({ left: 0, width: 0 });
  h.pointer("onPointerDown", 2);
  assert.equal(h.captures.size, 0);
  h.owner.getBoundingClientRect = () => ({ left: 10, width: 400 });
  h.owner.setPointerCapture = () => { throw new Error("synthetic capture unavailable"); };
  h.pointer("onPointerDown", 2);
  h.pointer("onPointerMove", 4);
  assert.deepEqual(h.calls, []);
  h.unmount();
});

test("CSS оставляет клавиатурный focus видимым и не отдаёт pointer перекрытым native inputs", () => {
  const css = readFileSync(path.join(__dirname, "../app/globals.css"), "utf8");
  assert.match(css, /\.range-slider input\[type="range"\][^{]*\{[^}]*pointer-events:\s*none/);
  assert.match(css, /\.range-input-min:focus-visible\s*~\s*\.range-thumb-min/);
  assert.match(css, /\.range-input-max:focus-visible\s*~\s*\.range-thumb-max/);
  assert.match(css, /\.range-slider\s*\{[^}]*touch-action:\s*pan-y/);
});
