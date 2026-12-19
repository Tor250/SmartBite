const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function load(filename, dependencies = {}) {
  const output = ts.transpileModule(readFileSync(path.join(__dirname, "../app", filename), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(output, { exports, Error, require(name) {
    if (Object.hasOwn(dependencies, name)) return dependencies[name];
    if (name === "react/jsx-runtime") return require(name);
    throw new Error("Неожиданный импорт: " + name);
  } });
  return exports;
}
function nodes(value) {
  if (Array.isArray(value)) return value.flatMap(nodes);
  return React.isValidElement(value) ? [value, ...nodes(value.props.children)] : [];
}
const sample = { id: 17, mode: "from_products", title: "Рис", ingredients: [], steps: [],
  estimated_difficulty: 3, personal_difficulty: null, is_saved: true };
const library = load("recipe-library.ts");
const context = load("recipe-context.ts");

// Настоящие hooks и обработчик компонента, без браузера, сети и настоящих аккаунтов.
function harness(changes = {}) {
  const slots = [], pending = new Map(), calls = [];
  let cursor = 0, tree, dirty = true, writes = 0;
  let props = { recipe: { ...sample }, token: "synthetic-session-a", busy: false,
    onSave(value) { return new Promise((resolve, reject) => calls.push({ value, resolve, reject })); }, ...changes };
  const changed = (a, b) => !a || a.length !== b.length || a.some((value, i) => !Object.is(value, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const index = cursor++, slot = slots[index] || (slots[index] = { value: typeof initial === "function" ? initial() : initial });
      return [slot.value, (update) => {
        const value = typeof update === "function" ? update(slot.value) : update;
        if (!Object.is(value, slot.value)) { slot.value = value; dirty = true; writes++; }
      }];
    },
    useRef(initial) { const index = cursor++; return (slots[index] || (slots[index] = { ref: { current: initial } })).ref; },
    useEffect(effect, deps) {
      const index = cursor++, slot = slots[index] || (slots[index] = {});
      if (changed(slot.deps, deps)) { slot.deps = deps; pending.set(index, effect); }
    },
  };
  const Component = load("RecipeDifficulty.tsx", { react: hooks, "./recipe-library": library, "./recipe-context": context }).default;
  function render() { dirty = false; cursor = 0; tree = Component(props); }
  async function settle() {
    let idle = 0;
    for (let turn = 0; turn < 40; turn++) {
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
  const h = { calls, settle, get writes() { return writes; },
    html: () => renderToStaticMarkup(tree),
    select() { const node = nodes(tree).find((node) => node.type === "select"); assert.ok(node); return node; },
    nodes: () => nodes(tree),
    async change(value) { const node = h.select(); assert.ok(!node.props.disabled); node.props.onChange({ target: { value } }); await settle(); },
    async props(patch) { props = { ...props, ...patch }; dirty = true; await settle(); },
    async succeed(call = calls.at(-1)) {
      props = { ...props, recipe: { ...props.recipe, personal_difficulty: call.value } }; dirty = true;
      call.resolve(); await settle();
    },
    async fail(error = new Error("Синтетический обрыв связи"), call = calls.at(-1)) { call.reject(error); await settle(); },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
  render(); return h;
}
async function ready(changes) { const h = harness(changes); await h.settle(); return h; }

test("Выбор сразу сохраняется без второй кнопки и подтверждается после ответа", async () => {
  const h = await ready();
  assert.equal(h.nodes().filter((node) => node.type === "button").length, 0);
  assert.match(h.html(), /сохраняется автоматически/);
  assert.equal(h.select().props.disabled, false);
  await h.change("4");
  assert.deepEqual(h.calls.map((call) => call.value), [4]);
  assert.equal(h.select().props.value, "4"); assert.equal(h.select().props.disabled, true);
  assert.match(h.html(), /Сохраняем оценку/);
  assert.doesNotMatch(h.html(), /Ваша оценка сложности сохранена/);
  await h.succeed();
  assert.equal(h.select().props.disabled, false);
  assert.match(h.html(), /Ваша оценка сложности сохранена/);
  assert.match(h.html(), /ваша оценка/); h.unmount();
});

test("Возврат к исходной оценке отправляет null и сразу сохраняется", async () => {
  const h = await ready({ recipe: { ...sample, personal_difficulty: 5 } });
  await h.change(""); assert.equal(h.calls[0].value, null); await h.succeed();
  assert.equal(h.select().props.value, "");
  assert.match(h.html(), /Возвращена исходная оценка сложности/);
  assert.match(h.html(), /приблизительная оценка рецепта/); h.unmount();
});

test("При обрыве возвращается прежняя оценка, повтор снова доступен", async () => {
  const h = await ready({ recipe: { ...sample, personal_difficulty: 2 } });
  await h.change("5"); await h.fail();
  assert.equal(h.select().props.value, "2"); assert.equal(h.select().props.disabled, false);
  assert.match(h.html(), /role="alert"/); assert.match(h.html(), /Синтетический обрыв связи/);
  assert.doesNotMatch(h.html(), /Ваша оценка сложности сохранена/);
  await h.change("5"); assert.equal(h.calls.length, 2); await h.succeed();
  assert.equal(h.select().props.value, "5"); assert.doesNotMatch(h.html(), /role="alert"/); h.unmount();
});

test("Повторные события до render не создают параллельных записей", async () => {
  const h = await ready(); const change = h.select().props.onChange;
  change({ target: { value: "2" } }); change({ target: { value: "5" } }); await h.settle();
  assert.deepEqual(h.calls.map((call) => call.value), [2]); await h.succeed(); h.unmount();
});

test("Busy, неизменная оценка и значения вне шкалы не вызывают запись", async () => {
  const h = await ready();
  for (const value of ["", "0", "6", "2.5", "NaN", " 3", "текст"]) h.select().props.onChange({ target: { value } });
  assert.equal(h.calls.length, 0);
  await h.props({ busy: true }); assert.equal(h.select().props.disabled, true);
  h.select().props.onChange({ target: { value: "2" } }); assert.equal(h.calls.length, 0);
  await h.props({ busy: false }); await h.change("2"); await h.succeed(); h.unmount();
});

test("Смена рецепта игнорирует старый обработчик и позднюю ошибку", async () => {
  const h = await ready(); const oldChange = h.select().props.onChange;
  await h.change("4"); const old = h.calls[0];
  await h.props({ recipe: { ...sample, id: 18, personal_difficulty: 1 } });
  oldChange({ target: { value: "5" } }); assert.equal(h.calls.length, 1);
  await h.fail(new Error("Ошибка прежнего рецепта"), old);
  assert.equal(h.select().props.value, "1"); assert.equal(h.select().props.disabled, false);
  assert.doesNotMatch(h.html(), /Ошибка прежнего рецепта|role="alert"/); h.unmount();
});

test("Поздний ответ прошлого аккаунта не показывает успех в новом аккаунте", async () => {
  const h = await ready(); await h.change("4"); const old = h.calls[0];
  await h.props({ token: "synthetic-session-b", recipe: { ...sample, personal_difficulty: 2 } });
  old.resolve(); await h.settle();
  assert.equal(h.select().props.value, "2"); assert.doesNotMatch(h.html(), /Ваша оценка сложности сохранена/);
  await h.change("3"); await h.succeed(); h.unmount();
});

test("После unmount нет обновлений состояния от позднего результата", async () => {
  const h = await ready(); await h.change("4"); h.unmount(); const before = h.writes;
  h.calls[0].resolve(); await Promise.resolve(); await Promise.resolve(); assert.equal(h.writes, before);
});

test("Гость и несохранённый рецепт не показывают недействующие controls", async () => {
  for (const changes of [{ token: "" }, { recipe: { ...sample, id: null } }]) {
    const h = await ready(changes);
    assert.equal(h.nodes().filter((node) => ["select", "button"].includes(node.type)).length, 0);
    assert.match(h.html(), /Сохраните рецепт в аккаунте/); assert.equal(h.calls.length, 0); h.unmount();
  }
});
