const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

function load(filename, dependencies = {}, globals = {}) {
  const source = readFileSync(path.join(__dirname, "../app", filename), "utf8");
  const compiled = ts.transpileModule(source, { compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const exports = {};
  vm.runInNewContext(compiled, { exports, Error, AbortController, ...globals,
    require(name) {
      if (Object.prototype.hasOwnProperty.call(dependencies, name)) return dependencies[name];
      if (name === "react" || name === "react/jsx-runtime") return require(name);
      throw new Error("Неожиданный импорт: " + name);
    },
  });
  return exports;
}
const mass = load("nutrition-mass.ts");
const labelText = load("label-text.ts");
const choices = load("nutrition-choices.ts");
const facts = { kcal: 200, protein: 10, fat: 5, carbs: 20 };
const label = { name: "Моя сохранённая этикетка", ...facts };
const ingredient = { name: "Продукт", quantity: "2 шт." };
const recipe = { id: 11, title: "Синтетический рецепт", ingredients: [ingredient] };
const product = (changes = {}) => ({ id: "manual", name: label.name, per_100g: facts,
  source: "Этикетка — данные пользователя", source_url: null, kind: "label", ...changes });
function calculated(grams = 125, changes = {}) {
  return { complete: true, note: "Синтетический расчёт", missing: [], total: facts, per_serving: facts,
    items: [{ food_id: "manual", grams, product: product(), nutrients: facts }], ...changes };
}
function saved(grams = 125, changes = {}) {
  return { items: [{ ...ingredient, grams, food_id: "manual", label: { ...label } }],
    servings: 3, saved: true, result: calculated(grams), ...changes };
}
function walk(value) {
  if (Array.isArray(value)) return value.flatMap(walk);
  if (!React.isValidElement(value)) return [];
  return [value, ...walk(value.props.children)];
}
function text(value) {
  if (value == null || typeof value === "boolean") return "";
  if (Array.isArray(value)) return value.map(text).join("");
  return React.isValidElement(value) ? text(value.props.children) : String(value);
}

const SavedPicker = () => null;

// Проверяем настоящий компонент; сеть, часы и render/effect-цикл синтетические.
function harness(options = {}) {
  const slots = [], pending = new Map(), calls = [];
  let props = { recipe, token: "synthetic-owner-a", ...options };
  let cursor = 0, dirty = false, tree, writes = 0;
  const changed = (a, b) => !a || !b || a.length !== b.length || a.some((value, i) => !Object.is(value, b[i]));
  const hooks = { ...React,
    useState(initial) {
      const index = cursor++;
      if (!slots[index]) slots[index] = { value: typeof initial === "function" ? initial() : initial };
      return [slots[index].value, (update) => {
        const value = typeof update === "function" ? update(slots[index].value) : update;
        if (!Object.is(value, slots[index].value)) { slots[index].value = value; dirty = true; writes++; }
      }];
    },
    useRef(initial) {
      const index = cursor++;
      if (!slots[index]) slots[index] = { value: { current: initial } };
      return slots[index].value;
    },
    useEffect(effect, deps) {
      const index = cursor++;
      const slot = slots[index] || (slots[index] = {});
      if (changed(slot.deps, deps)) { slot.deps = deps; pending.set(index, effect); }
    },
  };
  const Component = load("NutritionPanel.tsx", {
    react: hooks, "./label-text": labelText, "./nutrition-mass": mass, "./nutrition-choices": choices,
    "./SavedLabelPicker": { default: SavedPicker },
    "./api": { api(url, init = {}, token) {
      let resolve, reject;
      const promise = new Promise((done, fail) => { resolve = done; reject = fail; });
      calls.push({ url, init, token, resolve, reject });
      return promise;
    } },
  }).default;
  function render() { cursor = 0; dirty = false; tree = Component(props); return tree; }
  async function settle() {
    let idle = 0;
    for (let turn = 0; turn < 40; turn++) {
      let work = false;
      if (dirty || !tree) { render(); work = true; }
      if (pending.size) {
        const effects = [...pending.entries()]; pending.clear(); work = true;
        for (const [index, effect] of effects) {
          slots[index].cleanup?.();
          slots[index].cleanup = effect();
        }
      }
      await Promise.resolve();
      idle = !work && !dirty && !pending.size ? idle + 1 : 0;
      if (idle >= 4) return;
    }
    assert.fail("Синтетические эффекты не стабилизировались");
  }
  render();
  const result = {
    calls, render, settle,
    get writes() { return writes; },
    html: () => renderToStaticMarkup(tree),
    nodes: () => walk(tree),
    mass() {
      const node = walk(tree).find((node) => node.type === "input" && node.props.placeholder === "250 г или 0,25 кг");
      assert.ok(node, "Нужно поле ручной массы");
      return node;
    },
    submitButton() {
      const node = walk(tree).find((node) => node.type === "button" && node.props.type === "submit");
      assert.ok(node); return node;
    },
    submit() {
      const node = walk(tree).find((node) => node.type === "form");
      assert.ok(node);
      return node.props.onSubmit({ preventDefault() {} });
    },
    async writeMass(value) { result.mass().props.onChange({ target: { value } }); await settle(); },
    update(changes) { props = { ...props, ...changes }; return render(); },
    async initial(value = saved()) {
      const catalog = calls.find((call) => call.url === "/api/nutrition/catalog");
      const calculation = calls.find((call) => call !== catalog);
      assert.ok(catalog && calculation);
      catalog.resolve([]);
      calculation.resolve(value);
      await settle();
    },
    unmount() { for (const slot of slots) slot?.cleanup?.(); pending.clear(); },
  };
  return result;
}
async function ready(options = {}, value = saved()) {
  const h = harness(options); await h.settle(); await h.initial(value); return h;
}

test("Масса принимает граммы, килограммы, запятую и точку без округления до десятых", () => {
  for (const [input, expected] of [
    ["250", 250], ["250 г", 250], ["250 G", 250], ["0,25 кг", 250],
    ["0.29 kg", 290], ["0,07 КГ", 70], ["0,00029 kg", 0.29],
    ["0,05 г", 0.05], ["10 кг", 10000], ["  001,5 г  ", 1.5], ["250\u00a0г", 250],
  ]) {
    const value = mass.parseNutritionMass(input);
    assert.equal(value.error, null, input);
    assert.equal(value.grams, expected, input);
  }
  assert.equal(mass.parseNutritionMass("").grams, null);
  assert.equal(mass.parseNutritionMass("  ").error, null);
});

test("Объёмы, штуки, диапазоны, опасные числовые формы и недопустимая масса не угадываются", () => {
  for (const input of ["2 шт.", "100 мл", "1 л", "2 ложки", "100–200 г", "100-200 г",
    "по вкусу", "0", "0 кг", "-1 г", "10.0001 кг", "10001 г", "NaN", "Infinity",
    "1e3", "0x10", "1,2.3 г", "1 000 г", "+1", "1,", "1.", "1/2 кг", "1".repeat(41)]) {
    const value = mass.parseNutritionMass(input);
    assert.equal(value.grams, null, input);
    assert.ok(value.error, input);
  }
});

test("Сохранённые масса, этикетка, продукт, порции и источник восстанавливаются и сохраняются после ввода кг", async () => {
  const h = await ready();
  assert.equal(h.mass().props.value, "125");
  assert.match(h.html(), /Моя сохранённая этикетка|Уточнения сохранены/);
  assert.match(h.html(), /Этикетка — данные пользователя/);
  const servings = h.nodes().find((node) => node.type === "input" && node.props.max === "20");
  assert.equal(servings.props.value, 3);
  assert.equal(h.nodes().find((node) => node.type === "select").props.value, "manual");
  await h.writeMass("0,25 кг");
  assert.equal(h.mass().props.value, "0,25 кг");
  assert.doesNotMatch(h.html(), /Уточнения сохранены/);
  const pending = h.submit(); await h.settle();
  const call = h.calls.at(-1), body = JSON.parse(call.init.body);
  assert.equal(call.url, "/api/recipes/11/nutrition");
  assert.equal(call.init.method, "PUT");
  assert.equal(call.token, "synthetic-owner-a");
  assert.equal(body.items[0].grams, 250);
  assert.equal(body.items[0].quantity, "2 шт.");
  assert.equal(body.items[0].food_id, "manual");
  assert.deepEqual(body.items[0].label, label);
  assert.equal(body.servings, 3);
  call.resolve(saved(250)); await pending; await h.settle();
  assert.equal(h.mass().props.value, "250");
  assert.match(h.html(), /Уточнения сохранены/);
  assert.match(h.html(), /Этикетка — данные пользователя/);
});

test("Начальная масса рецепта приходит из сервера; ручная десятичная масса отправляется числом", async () => {
  const original = { name: "рис", quantity: "0,25 кг" };
  const initial = calculated(250, { items: [{ food_id: "rice", grams: 250,
    product: product({ id: "rice", name: "Рис сухой", source: "Синтетический USDA", kind: "generic" }), nutrients: facts }] });
  const h = await ready({ recipe: { id: null, title: "Рис", ingredients: [original] }, token: "" }, initial);
  const first = h.calls.find((call) => call.url === "/api/nutrition/estimate");
  assert.equal(JSON.parse(first.init.body).items[0].grams, null);
  assert.equal(h.mass().props.value, "250");
  await h.writeMass("0,07 кг");
  const pending = h.submit(); await h.settle();
  const call = h.calls.at(-1), body = JSON.parse(call.init.body);
  assert.equal(call.url, "/api/nutrition/estimate");
  assert.equal(body.items[0].grams, 70);
  assert.equal(body.items[0].quantity, "0,25 кг");
  call.resolve({ ...initial, items: initial.items.map((row) => ({ ...row, grams: 70 })) });
  await pending; await h.settle();
  assert.equal(h.mass().props.value, "70");
});

test("Некорректная и промежуточная масса остаётся в поле и блокирует даже прямой submit", async () => {
  const h = await ready();
  for (const input of ["100 мл", "0,", "10.0001 кг"]) {
    await h.writeMass(input);
    assert.equal(h.mass().props.value, input);
    assert.equal(h.mass().props["aria-invalid"], true);
    assert.equal(h.submitButton().props.disabled, true);
    const count = h.calls.length;
    await h.submit(); await h.settle();
    assert.equal(h.calls.length, count);
  }
  await h.writeMass("0,25 кг");
  assert.equal(h.submitButton().props.disabled, false);
  assert.equal(h.mass().props["aria-invalid"], false);
  await h.writeMass("");
  assert.equal(h.mass().props.value, "");
  const pending = h.submit(); await h.settle();
  const call = h.calls.at(-1);
  assert.equal(JSON.parse(call.init.body).items[0].grams, null);
  call.resolve(saved(null, { result: calculated(null, { complete: false, per_serving: null }) }));
  await pending; await h.settle();
});

test("Смена аккаунта или рецепта скрывает старый источник, массу, этикетку и ошибку до effect", async () => {
  for (const changes of [{ token: "synthetic-owner-b" }, { recipe: { ...recipe, id: 12, title: "Другой рецепт" } }]) {
    const h = await ready();
    await h.writeMass("0,25 кг");
    const pending = h.submit(); await h.settle();
    h.calls.at(-1).reject(new Error("OLD_OWNER_ERROR"));
    await pending; await h.settle();
    assert.match(h.html(), /OLD_OWNER_ERROR/);
    const staleSubmit = h.nodes().find((node) => node.type === "form").props.onSubmit;
    const count = h.calls.length;
    h.update(changes);
    assert.doesNotMatch(h.html(), /OLD_OWNER_ERROR|Моя сохранённая этикетка|Этикетка — данные пользователя|0,25 кг|125/);
    assert.match(h.html(), /Загружаем расчёт для этого рецепта/);
    await staleSubmit({ preventDefault() {} });
    assert.equal(h.calls.length, count);
    await h.settle();
    assert.doesNotMatch(h.html(), /OLD_OWNER_ERROR|Моя сохранённая этикетка/);
  }
});

test("Поздний пересчёт старого владельца игнорируется даже до cleanup и не меняет loading нового", async () => {
  for (const beforeEffect of [true, false]) {
    const h = await ready();
    const pending = h.submit(); await h.settle();
    const old = h.calls.at(-1);
    h.update({ token: "synthetic-owner-b" });
    if (!beforeEffect) { await h.settle(); assert.equal(old.init.signal.aborted, true); }
    const writes = h.writes;
    old.resolve(saved(999, { result: calculated(999, { note: "OLD_PRIVATE_RESULT" }) }));
    await pending;
    if (beforeEffect) assert.equal(h.writes, writes);
    await h.settle();
    assert.doesNotMatch(h.html(), /OLD_PRIVATE_RESULT|Уточнения сохранены|999/);
    assert.match(h.html(), /Рассчитываем пищевую ценность/);
  }
});

test("Поздние ответы каталога и начального сохранённого расчёта не возвращают старую форму", async () => {
  const h = harness(); await h.settle();
  const old = [...h.calls];
  h.update({ recipe: { ...recipe, id: 99, ingredients: [{ name: "Новый продукт", quantity: "1 шт." }] } });
  assert.doesNotMatch(h.html(), /Моя сохранённая этикетка/);
  old.find((call) => call.url === "/api/nutrition/catalog").resolve([]);
  old.find((call) => call.url !== "/api/nutrition/catalog").resolve(saved());
  for (let turn = 0; turn < 6; turn++) await Promise.resolve();
  assert.doesNotMatch(h.html(), /Моя сохранённая этикетка|Этикетка — данные пользователя/);
  await h.settle();
  assert.doesNotMatch(h.html(), /Моя сохранённая этикетка/);
});

test("Поздний пересчёт сохранённой этикетки отменяется при смене рецепта и не переносит источник", async () => {
  const h = await ready(); const pending = h.submit(); await h.settle();
  const calculation = h.calls.at(-1);
  h.update({ recipe: { ...recipe, id: 22 } }); await h.settle();
  assert.equal(calculation.init.signal.aborted, true);
  calculation.resolve(saved(125, { result: calculated(125, { items: [{ food_id: "off:12345678", grams: 125,
    product: product({ id: "off:12345678", name: "OLD_LABEL", source: "OLD_SOURCE" }), nutrients: facts }] }) }));
  await pending; await h.settle();
  assert.doesNotMatch(h.html(), /OLD_LABEL|OLD_SOURCE/); h.unmount();
});

test("Повтор submit не дублирует запрос, закрытая форма не получает позднюю ошибку", async () => {
  const h = await ready();
  const pending = h.submit();
  const second = h.submit();
  await h.settle();
  assert.equal(h.calls.filter((call) => call.init.method === "PUT").length, 1);
  await second;
  const old = h.calls.at(-1);
  h.unmount();
  const writes = h.writes;
  assert.equal(old.init.signal.aborted, true);
  old.reject(new Error("PRIVATE_LATE_ERROR")); await pending; await h.settle();
  assert.equal(h.writes, writes);
});

test("SSR не делает запросов и не выводит ингредиенты или токен из props до восстановления формы", () => {
  const Component = load("NutritionPanel.tsx", {
    "./label-text": labelText, "./nutrition-mass": mass, "./nutrition-choices": choices,
    "./SavedLabelPicker": { default: SavedPicker },
    "./api": { api: () => assert.fail("SSR API") },
  }).default;
  const html = renderToStaticMarkup(React.createElement(Component, {
    recipe: { ...recipe, ingredients: [{ name: "PRIVATE_INGREDIENT", quantity: "PRIVATE_QUANTITY" }] },
    token: "PRIVATE_SESSION",
  }));
  assert.match(html, /Загружаем расчёт для этого рецепта/);
  assert.doesNotMatch(html, /PRIVATE_INGREDIENT|PRIVATE_QUANTITY|PRIVATE_SESSION/);
});


test("Российский каталог запрашивается для гостевого расчёта и повторного пересчёта", async () => {
  const h = await ready({ recipe: { ...recipe, id: null }, token: "" }, calculated());
  for (const call of h.calls) assert.equal(call.init.headers["X-Nutrition-Catalog"], "russian");
  await h.writeMass("100 г"); const pending = h.submit(); await h.settle();
  const call = h.calls.at(-1); assert.equal(call.init.headers["X-Nutrition-Catalog"], "russian");
  call.resolve(calculated(100)); await pending; await h.settle(); h.unmount();
});

test("Российские карточки показаны первыми, USDA явно обозначен запасным и не выбирается вместо пользователя", async () => {
  const h = harness(); await h.settle();
  const russian = product({ id: "ru:sample", name: "Российский йогурт 2%" });
  const reference = product({ id: "usda:sample", name: "Йогурт усреднённый", kind: "generic" });
  const labelFood = product({ id: "off:12345678", name: "Своя упаковка" });
  h.calls.find((call) => call.url === "/api/nutrition/catalog").resolve([reference, labelFood, russian]);
  h.calls.find((call) => call.url !== "/api/nutrition/catalog").resolve(saved(null, {
    items: [{ ...ingredient, grams: 100, food_id: null }],
    result: calculated(100, { complete: false, per_serving: null, items: [{ food_id: null, grams: 100,
      product: null, nutrients: null, candidate_ids: [russian.id, reference.id], match_status: "needs_choice" }] }),
  }));
  await h.settle();
  const labels = h.nodes().filter((node) => node.type === "optgroup").map((node) => node.props.label);
  assert.deepEqual(labels, ["Российские продукты", "Запасной справочник (USDA)", "Другие этикетки"]);
  const select = h.nodes().find((node) => node.type === "select"); assert.equal(select.props.value, "");
  assert.match(h.html(), /Йогурт усреднённый · запасной справочник USDA/);
  select.props.onChange({ target: { value: russian.id } }); await h.settle();
  const pending = h.submit(); await h.settle(); const call = h.calls.at(-1);
  assert.equal(call.init.method, "PUT"); assert.equal(call.init.headers["X-Nutrition-Catalog"], "russian");
  assert.equal(JSON.parse(call.init.body).items[0].food_id, russian.id);
  call.resolve(saved(100, { items: [{ ...ingredient, grams: 100, food_id: russian.id }],
    result: calculated(100, { items: [{ food_id: russian.id, grams: 100, product: russian, nutrients: facts }] }) }));
  await pending; await h.settle(); assert.equal(h.nodes().find((node) => node.type === "select").props.value, russian.id);
  h.unmount();
});

test("Сохранённый российский товар остаётся доступен, даже если его нет в текущем каталоге", async () => {
  const russian = product({ id: "ru:saved", name: "Сохранённая российская этикетка" });
  const value = saved(80, { items: [{ ...ingredient, grams: 80, food_id: russian.id }],
    result: calculated(80, { items: [{ food_id: russian.id, grams: 80, product: russian, nutrients: facts }] }) });
  const h = await ready({}, value);
  assert.equal(h.calls.find((call) => call.url === "/api/recipes/11/nutrition").init.headers["X-Nutrition-Catalog"], "russian");
  assert.equal(h.nodes().find((node) => node.type === "select").props.value, russian.id);
  assert.match(h.html(), /Сохранённая российская этикетка/); h.unmount();
});


test("Внешнего поиска и ввода штрихкода нет, ручная этикетка и локальный расчёт остаются", async () => {
  const h = await ready();
  assert.doesNotMatch(h.html(), /штрихкод|Найти товар|openfoodfacts/i);
  assert.match(h.html(), /Своя этикетка|Значения с этикетки на 100 г/);
  assert.ok(h.calls.every((call) => !call.url.includes("/nutrition/product/")));
  await h.writeMass("100 г"); const pending = h.submit(); await h.settle();
  const call = h.calls.at(-1); assert.equal(call.init.method, "PUT");
  const body = JSON.parse(call.init.body); assert.equal(body.items[0].food_id, "manual");
  call.resolve(saved(100)); await pending; await h.settle();
  assert.ok(h.calls.every((call) => !call.url.includes("/nutrition/product/"))); h.unmount();
});

test("Прежний off-снимок читается и пересчитывается локально без внешней ссылки или поиска", async () => {
  const off = product({ id: "off:12345678", name: "Моя прежняя упаковка", source: "Open Food Facts (ODbL)",
    source_url: "https://world.openfoodfacts.org/product/12345678" });
  const snapshot = (grams) => saved(grams, { items: [{ ...ingredient, grams, food_id: off.id }],
    result: calculated(grams, { items: [{ food_id: off.id, grams, product: off, nutrients: facts }] }) });
  const h = await ready({}, snapshot(125));
  assert.equal(h.nodes().find((node) => node.type === "select").props.value, off.id);
  assert.match(h.html(), /ранее сохранённая этикетка/);
  assert.ok(h.nodes().every((node) => node.type !== "a" || !String(node.props.href).includes("openfoodfacts")));
  await h.writeMass("150 г"); const pending = h.submit(); await h.settle();
  const call = h.calls.at(-1); assert.equal(JSON.parse(call.init.body).items[0].food_id, off.id);
  call.resolve(snapshot(150)); await pending; await h.settle();
  assert.equal(h.nodes().find((node) => node.type === "select").props.value, off.id);
  assert.ok(h.calls.every((call) => !call.url.includes("/nutrition/product/"))); h.unmount();
});


test("Карточка магазина требует выбора, сохраняет конкретную упаковку и показывает источник без запроса к магазину", async () => {
  const h = harness(); await h.settle();
  const source = "https://5ka.ru/product/yogurt-teos-grecheskiy-2-250g--3697856/";
  const teos = product({ id: "ru:teos-greek-yogurt-2-250g", name: "Teos — йогурт «Греческий» 2%, 250 г",
    per_100g: { kcal: 66.8, protein: 8, fat: 2, carbs: 4.2 },
    source: "Карточка товара «Пятёрочки»; на 100 г; сверено 21.12.2026", source_url: source });
  h.calls.find((call) => call.url === "/api/nutrition/catalog").resolve([teos]);
  h.calls.find((call) => call.url !== "/api/nutrition/catalog").resolve(saved(100, {
    items: [{ ...ingredient, grams: 100, food_id: null }],
    result: calculated(100, { complete: false, per_serving: null, items: [{ food_id: null,
      grams: 100, product: null, nutrients: null, candidate_ids: [teos.id], match_status: "needs_choice" }] }),
  }));
  await h.settle();
  const select = h.nodes().find((node) => node.type === "select");
  assert.equal(select.props.value, "");
  assert.match(h.html(), /Teos/);
  select.props.onChange({ target: { value: teos.id } }); await h.settle();
  await h.writeMass("250 г");
  const pending = h.submit(); await h.settle();
  const call = h.calls.at(-1), body = JSON.parse(call.init.body);
  assert.equal(body.items[0].food_id, teos.id);
  assert.equal(body.items[0].grams, 250);
  const nutrients = { kcal: 167, protein: 20, fat: 5, carbs: 10.5 };
  call.resolve(saved(250, { items: [{ ...ingredient, grams: 250, food_id: teos.id }],
    result: calculated(250, { total: nutrients, items: [{ food_id: teos.id, grams: 250,
      product: teos, nutrients }] }) }));
  await pending; await h.settle();
  assert.equal(h.nodes().find((node) => node.type === "select").props.value, teos.id);
  assert.ok(h.nodes().some((node) => node.type === "a" && node.props.href === source));
  assert.match(h.html(), /Пятёрочки/);
  assert.match(h.html(), /21\.12\.2026/);
  assert.ok(h.calls.every((request) => request.url.startsWith("/api/")));
  h.unmount();
});


test("Смена вида творога отправляет отдельный товар и восстанавливает его источник после сохранения", async () => {
  const curdIngredient = { name: "творог", quantity: "200 г" };
  const cards = [
    product({ id: "ru:prostokvashino-curd-5-200g", name: "Простоквашино — творог 5%, 200 г",
      per_100g: { kcal: 117, protein: 15, fat: 5, carbs: 3 },
      source: "Карточка товара «Пятёрочки»; на 100 г; сверено 21.12.2026",
      source_url: "https://5ka.ru/product/tvorog-prostokvashino-5-bzmzh-200g--4121613/" }),
    product({ id: "ru:prostokvashino-soft-curd-5-170g", name: "Простоквашино — творог Нежный мягкий 5%, 170 г",
      per_100g: { kcal: 95, protein: 8.6, fat: 5, carbs: 4 },
      source: "Карточка товара «Пятёрочки»; на 100 г; сверено 21.12.2026",
      source_url: "https://5ka.ru/product/tvorog-prostokvashino-nezhnyy-myagkiy-5-bzmzh-170g--4274201/" }),
    product({ id: "ru:prostokvashino-curd-5-290g", name: "Простоквашино — творог рассыпчатый 5%, 290 г",
      per_100g: { kcal: 121, protein: 16, fat: 5, carbs: 3 },
      source: "Карточка товара «Пятёрочки»; на 100 г; сверено 21.12.2026",
      source_url: "https://5ka.ru/product/tvorog-prostokvashino-rassypchatyy-5-bzmzh-290g--4425629/" }),
  ];
  const h = harness({ recipe: { ...recipe, ingredients: [curdIngredient] } }); await h.settle();
  h.calls.find((call) => call.url === "/api/nutrition/catalog").resolve(cards);
  h.calls.find((call) => call.url !== "/api/nutrition/catalog").resolve(saved(200, {
    items: [{ ...curdIngredient, grams: 200, food_id: null }], servings: 2,
    result: calculated(200, { complete: false, per_serving: null, items: [{ food_id: null,
      grams: 200, product: null, nutrients: null, candidate_ids: cards.map((card) => card.id),
      match_status: "needs_choice" }] }),
  }));
  await h.settle();
  assert.equal(h.nodes().find((node) => node.type === "select").props.value, "");
  for (const card of [...cards, cards[0]]) {
    h.nodes().find((node) => node.type === "select").props.onChange({ target: { value: card.id } });
    await h.settle();
    const pending = h.submit(); await h.settle();
    const call = h.calls.at(-1), body = JSON.parse(call.init.body);
    assert.deepEqual(body.items[0], { ...curdIngredient, food_id: card.id, grams: 200 });
    assert.equal(body.servings, 2);
    assert.equal(call.init.headers["X-Nutrition-Catalog"], "russian");
    const total = Object.fromEntries(Object.entries(card.per_100g).map(([key, value]) => [key, value * 2]));
    call.resolve(saved(200, { items: [{ ...curdIngredient, grams: 200, food_id: card.id }], servings: 2,
      result: calculated(200, { total, per_serving: card.per_100g, items: [{ food_id: card.id,
        grams: 200, product: card, nutrients: total }] }) }));
    await pending; await h.settle();
    assert.equal(h.nodes().find((node) => node.type === "select").props.value, card.id);
    assert.ok(h.html().includes(card.source_url));
    assert.match(h.html(), /Уточнения сохранены|Карточка товара/);
  }
  assert.ok(h.calls.every((call) => call.url.startsWith("/api/")));
  h.unmount();
});


test("Свою этикетку копируют явно без запроса и без изменения массы или порций", async () => {
  const h = await ready();
  await h.writeMass("0,25 кг");
  const picker = h.nodes().find((node) => node.type === SavedPicker); assert.ok(picker);
  assert.equal(picker.props.token, "synthetic-owner-a"); assert.equal(picker.props.ingredientName, ingredient.name);
  const selected = { name: "Другой мой йогурт", kcal: 100, protein: 10, fat: 2, carbs: 3 };
  const before = h.calls.length;
  assert.equal(picker.props.onChoose(selected), true); await h.settle();
  assert.equal(h.calls.length, before); assert.equal(h.mass().props.value, "0,25 кг");
  assert.equal(h.nodes().find((node) => node.type === "input" && node.props.max === "20").props.value, 3);
  assert.doesNotMatch(h.html(), /Уточнения сохранены/);
  const pending = h.submit(); await h.settle(); const call = h.calls.at(-1), body = JSON.parse(call.init.body);
  assert.equal(call.init.method, "PUT"); assert.equal(body.items[0].grams, 250); assert.equal(body.servings, 3);
  assert.equal(body.items[0].name, ingredient.name); assert.equal(body.items[0].quantity, ingredient.quantity);
  assert.equal(body.items[0].food_id, "manual"); assert.deepEqual(body.items[0].label, selected);
  assert.equal(Object.hasOwn(body.items[0].label, "key"), false);
  call.resolve(saved(250, { items: [{ ...ingredient, grams: 250, food_id: "manual", label: selected }] }));
  await pending; await h.settle(); h.unmount();
});

test("Этикетка с известными нулями не подставляет массу на 100 г за пользователя", async () => {
  const initial = saved(null, { items: [{ ...ingredient, food_id: null, grams: null }],
    result: calculated(null, { complete: false, per_serving: null, items: [{ food_id: null, grams: null, product: null, nutrients: null }] }) });
  const h = await ready({}, initial);
  const selected = { name: "Моя этикетка с нулями", kcal: 0, protein: 0, fat: 0, carbs: 0 };
  assert.equal(h.nodes().find((node) => node.type === SavedPicker).props.onChoose(selected), true); await h.settle();
  assert.equal(h.mass().props.value, "");
  const pending = h.submit(); await h.settle(); const call = h.calls.at(-1), body = JSON.parse(call.init.body);
  assert.equal(body.items[0].grams, null); assert.equal(body.servings, 3); assert.deepEqual(body.items[0].label, selected);
  call.resolve(initial); await pending; await h.settle(); h.unmount();
});

test("Старый выбор этикетки не затрагивает другой рецепт или аккаунт; гостю список не предлагается", async () => {
  for (const change of [{ token: "synthetic-owner-b" }, { recipe: { ...recipe, id: 12, title: "Другой рецепт" } }]) {
    const h = await ready(); const old = h.nodes().find((node) => node.type === SavedPicker).props.onChoose;
    h.update(change); const writes = h.writes;
    assert.equal(old({ ...label, kcal: 99 }), false); assert.equal(h.writes, writes); h.unmount();
  }
  const guest = await ready({ token: "", recipe: { ...recipe, id: null } }, calculated());
  assert.equal(guest.nodes().some((node) => node.type === SavedPicker), false);
  assert.equal(guest.calls.some((call) => call.url === "/api/nutrition/saved-labels"), false); guest.unmount();
});


test("Свою этикетку можно назвать; числа с сотыми сохраняются без принудительного округления", async () => {
  const h = await ready();
  const nameInput = () => h.nodes().find((node) => node.type === "input" && node.props.maxLength === 200);
  assert.ok(nameInput()); nameInput().props.onChange({ target: { value: "   " } }); await h.settle();
  assert.equal(nameInput().props.value, "   "); assert.equal(h.submitButton().props.disabled, true);
  assert.equal(nameInput().props["aria-invalid"], true); assert.match(h.html(), /Укажите название/);
  const name = "  Мой греческий йогурт 2%  ";
  nameInput().props.onChange({ target: { value: name } }); await h.settle();
  const numeric = h.nodes().filter((node) => node.type === "input" && node.props.type === "number" && node.props.max !== "20");
  assert.equal(numeric.length, 4); assert.ok(numeric.every((node) => node.props.step === "any"));
  numeric[1].props.onChange({ target: { value: "3.52" } });
  numeric[2].props.onChange({ target: { value: "0.19" } }); await h.settle();
  const pending = h.submit(); await h.settle(); const call = h.calls.at(-1), body = JSON.parse(call.init.body);
  assert.equal(body.items[0].label.name, name); assert.equal(body.items[0].label.protein, 3.52);
  assert.equal(body.items[0].label.fat, 0.19); assert.equal(body.items[0].name, ingredient.name);
  call.resolve(saved()); await pending; await h.settle(); h.unmount();
});

test("Автоматический расчёт гостя даёт итог за блюдо, а не выдуманную порцию", async () => {
  const h = await ready({ token: "" }, calculated(120));
  assert.match(h.html(), /За всё блюдо/);
  assert.match(h.html(), /≈ 200 ккал/);
  assert.doesNotMatch(h.html(), /На порцию/);
  assert.equal(h.nodes().find(n => n.type === "details").props.open, false);
  assert.ok(h.calls.every(call => call.init.method !== "PUT"));
  await h.writeMass("250 г");
  assert.doesNotMatch(h.html(), /≈ 200 ккал/);
  h.unmount();
});

test("Известный ноль сохраняется; порции от сохранённой записи видны без записи в базу", async () => {
  const h = await ready({}, saved(100, { result: calculated(100, { per_serving: { ...facts, kcal: 0 } }) }));
  assert.match(h.html(), /На порцию · всего порций: 3/);
  assert.match(h.html(), /≈ 0 ккал/);
  assert.ok(h.calls.every(call => call.init.method !== "PUT"));
  h.unmount();
});

test("Отсутствующие значения не выглядят как нули", async () => {
  const h = await ready({ token: "" }, calculated(null, { complete: false, per_serving: null,
    items: [{ product: null, grams: null, food_id: null, nutrients: null }] }));
  assert.match(h.html(), /Уточните продукты или массу/);
  assert.doesNotMatch(h.html(), /≈|На порцию/);
  h.unmount();
});

test("Подытог на часть блюда и редактирование только недостающих строк", async () => {
  const unknown = { name: "Перец", quantity: "1 шт." };
  const partial = calculated(125, { complete: false, per_serving: null });
  partial.items.push({ food_id: null, grams: null, product: null, nutrients: null });
  const h = await ready({ recipe: { ...recipe, ingredients: [ingredient, unknown] }, token: "" }, partial);
  assert.match(h.html(), /учтено 1 из 2/);
  assert.doesNotMatch(h.html(), /На порцию|За всё блюдо/);
  const fields = () => h.nodes().filter(n => n.type === "fieldset");
  assert.deepEqual(fields().map(n => n.props.hidden), [true, false]);
  h.nodes().find(n => n.type === "button" && text(n).startsWith("Проверить все продукты")).props.onClick();
  await h.settle();
  assert.deepEqual(fields().map(n => n.props.hidden), [false, false]);
  h.unmount();
});

const pack = "Пищевая ценность на 100 г продукта: жиры — 5 г; 515 кДж / 123 ккал,\nбелки: 16,5 г, углеводы 3.2 г";
const expectedPack = { kcal: 123, protein: 16.5, fat: 5, carbs: 3.2 };
test("Блок с упаковки: порядок, запятая, пробелы, кДж и ккал", () => {
  for (const raw of [pack, pack.toUpperCase().replace("100 Г", "100\u202FГ"),
    "в 100г: Калорийность 123 ккал белки 16,5г жиры 5г углеводы 3.2г",
    "На 100 граммов: углеводы 3,2 г, жиры 5 г, белки 16.5 г, энергетическая ценность — 123 ккал / 515 кДж."]) {
    assert.deepEqual({ ...labelText.readLabelText(raw).facts }, expectedPack, raw);
  }
  assert.deepEqual({ ...labelText.readLabelText("на 100 г: 0 ккал, белки 0 г, углеводы 0 г, жиры 0 г").facts },
    { kcal: 0, carbs: 0, fat: 0, protein: 0 });
});

test("Не подменяем граммы порцией или объёмом, не выбираем одну колонку из двух", () => {
  for (const invalid of ["100 мл", "порцию", "150 г", "1 кг", "100 г сухой смеси", "упаковку", "100 мг", "100 г / 1 порцию"]) {
    assert.equal(labelText.readLabelText(pack.replace("100 г продукта", invalid)).facts, null);
  }
  for (const raw of [pack.repeat(2), pack + " Белки 16 г", pack.replace(" / 123 ккал", ""),
    pack + " / 1 ккал", pack + " 20%", " ".repeat(800) + pack, pack + " какая-то строка", pack.slice(0, -4)]) {
    assert.equal(labelText.readLabelText(raw).facts, null, raw);
  }
});

test("Пределы и неоднозначные числа: без округления и догадок", () => {
  for (const value of ["<1", "3,2–4", "-5", "3/5", "1e2", "3.0005", "1,5,7", "99", "101", "не более 1", "0.5%"]) {
    assert.equal(labelText.readLabelText(pack.replace("3.2", value)).facts, null, value);
  }
  assert.equal(labelText.readLabelText(pack.replace("123 ккал", "1001 ккал")).facts, null);
  assert.equal(labelText.readLabelText(pack.replace("3.2 г", "3.2 мг")).facts, null);
});

function pasteButton(h, name) {
  return h.nodes().find(n => n.type === "button" && text(n) === name);
}
async function startPaste(h) {
  h.nodes().find(n => n.type === "button" && text(n).startsWith("Проверить все продукты")).props.onClick();
  await h.settle();
  pasteButton(h, "Вставить текст этикетки").props.onClick(); await h.settle();
  const field = h.nodes().find(n => n.type === "textarea");
  field.props.onChange({ target: { value: pack } }); await h.settle();
  return field;
}

test("Предпросмотр не сохраняет текст и не подменяет название, порции или массу, можно уточнить числа", async () => {
  const h = await ready();
  await startPaste(h);
  assert.match(h.html(), /Сверьте с упаковкой: 123 ккал/);
  assert.equal(h.submitButton().props.disabled, true);
  await h.submit(); await h.settle();
  assert.equal(h.calls.length, 2);
  pasteButton(h, "Заполнить четыре поля").props.onClick(); await h.settle();
  assert.doesNotMatch(h.html(), /515 кДж/);
  const number = h.nodes().find(n => n.type === "input" && n.props.max === "1000");
  assert.equal(number.props.value, 123);
  number.props.onChange({ target: { value: "122" } }); await h.settle();
  const pending = h.submit(); await h.settle();
  const request = h.calls.at(-1), body = JSON.parse(request.init.body);
  assert.equal(request.init.method, "PUT");
  assert.equal(body.servings, 3);
  assert.deepEqual(body.items[0], { ...saved().items[0], label: { name: label.name, ...expectedPack, kcal: 122 } });
  assert.doesNotMatch(request.init.body, /515 кДж|Пищевая ценность/);
  request.resolve(saved()); await pending; h.unmount();
});

test("Длинную вставку не обрезаем до правдоподобных чисел, отмена сохраняет прежнюю этикетку", async () => {
  const h = await ready();
  const field = await startPaste(h);
  let prevented = false;
  field.props.onPaste({ currentTarget: { value: "", selectionStart: 0, selectionEnd: 0 },
    clipboardData: { getData: () => pack + " ".repeat(850) + pack }, preventDefault() { prevented = true; } });
  await h.settle();
  assert.ok(prevented);
  assert.match(h.html(), /Слишком длинный/);
  assert.equal(pasteButton(h, "Заполнить четыре поля"), undefined);
  pasteButton(h, "Отменить вставку").props.onClick(); await h.settle();
  assert.equal(h.submitButton().props.disabled, false);
  assert.equal(h.nodes().find(n => n.type === "input" && n.props.max === "1000").props.value, facts.kcal);
  assert.equal(h.calls.length, 2); h.unmount();
});

test("Смена аккаунта закрывает буфер этикетки, старое подтверждение ничего не меняет", async () => {
  const h = await ready();
  await startPaste(h);
  const apply = pasteButton(h, "Заполнить четыре поля").props.onClick;
  h.update({ token: "synthetic-owner-b" });
  assert.doesNotMatch(h.html(), /кДж|Сверьте с упаковкой/);
  const writes = h.writes;
  apply(); assert.equal(h.writes, writes);
  await h.settle(); h.unmount();
});

async function labelPhotoDraft() {
  let accept;
  const h = await ready({ renderPhoto: fn => { accept = fn; return null; } });
  h.nodes().find(n => n.type === "button" && text(n).startsWith("Проверить все продукты")).props.onClick();
  await h.settle();
  pasteButton(h, "Этикетка из текста или фото").props.onClick(); await h.settle();
  assert.equal(typeof accept, "function");
  return { h, accept };
}

test("Из фото в выбранную этикетку — через сверку, без отправки текста и автосохранения", async () => {
  const { h, accept } = await labelPhotoDraft();
  const line = "На 100 г: 123 ккал, белки 16,5 г, жиры 5 г, углеводы 3,2 г";
  accept(line); await h.settle();
  assert.match(h.html(), /Сверьте с упаковкой: 123 ккал/);
  assert.equal(h.calls.length, 2);
  assert.equal(h.submitButton().props.disabled, true);
  assert.equal(h.nodes().find(n => n.props.max === "1000").props.value, facts.kcal);
  pasteButton(h, "Заполнить четыре поля").props.onClick(); await h.settle();
  assert.equal(h.calls.length, 2);
  const pending = h.submit(); await h.settle();
  const call = h.calls.at(-1), body = JSON.parse(call.init.body);
  assert.deepEqual(body.items[0], { ...saved().items[0], label: { name: label.name, ...expectedPack } });
  assert.equal(body.servings, 3);
  assert.doesNotMatch(call.init.body, /белки|На 100 г|photo/);
  call.resolve(saved()); await pending; h.unmount();
});

test("Отложенный перенос не заменяет текст, отменённый ввод или данные другого аккаунта", async () => {
  for (const action of ["cancel", "text", "owner"]) {
    const { h, accept } = await labelPhotoDraft();
    if (action === "owner") h.update({token:"next-session"});
    if (action === "cancel") pasteButton(h, "Отменить вставку").props.onClick();
    if (action === "text") h.nodes().find(n => n.type === "textarea").props.onChange({target:{ value:"ввожу сам" }});
    await h.settle();
    accept(pack); await h.settle();
    assert.doesNotMatch(h.html(), /Сверьте с упаковкой: 123 ккал/);
    if (action === "text") assert.equal(h.nodes().find(n => n.type === "textarea").props.value, "ввожу сам");
    h.unmount();
  }
});
