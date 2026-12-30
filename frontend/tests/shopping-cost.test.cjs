const assert = require("node:assert/strict");
const { test } = require("node:test");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");
function load(file, deps = {}, globals = {}) {
  const js = ts.transpileModule(readFileSync(path.resolve(__dirname, "../app", file), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX },
  }).outputText;
  const exports = {};
  vm.runInNewContext(js, { exports, ...globals, require: name => deps[name] ?? require(name) });
  return exports;
}
const lib = load("shopping-cost.ts");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");
const item = (name, quantity) => ({name, quantity});
const row = s => lib.rowsFor([item("Товар",s)], [false])[0];
const cost = (n,size,price) => lib.lineCost(row(n),{price,size});
const check = v => [v.count,v.pay,v.portion];

test("Фасовка округляется вверх, цена использованной части — до копейки", () => {
  assert.deepEqual(check(cost("450 г","400","99,90")), [2n,19980n,11239n]);
  assert.deepEqual(check(cost("1,2 кг","400","70")), [3n,21000n,21000n]);
  assert.deepEqual(check(cost("3 шт.","10","129.99")), [1n,12999n,3900n]);
  assert.deepEqual(check(cost("0,5 шт","1","0,01")), [1n,1n,1n]);
  assert.deepEqual(check(cost("1 л","330","75")), [4n,30000n,22727n]);
});

test("Продажа на вес и в розлив без округления до пачки", () => {
  for (const s of ["0,35 л", "350 г"]) {
    assert.deepEqual(check(lib.lineCost(row(s),{price:"150",size:"",loose:true})), [null,5250n,5250n]);
  }
});

test("Запасы не оплачиваются, повторы объединяются перед округлением, масса отдельно от объёма", () => {
  const items = [item(" Рис","0,2 кг"),item("рис","150 г"),item("рис","1 л"),item("рис","0,4 кг")];
  const rows = lib.rowsFor(items, [false,false,false,true]);
  assert.equal(rows.length,2);
  assert.equal(rows[0].amount,"350");
  assert.equal(rows[1].amount,"1000");
  assert.deepEqual(check(lib.lineCost(rows[0],{price:"100",size:"400"})),[1n,10000n,8750n]);
  const next = lib.rowsFor(items, [false,true,true,false]);
  assert.equal(next[0].key,rows[0].key);
  assert.equal(next[0].amount,"600");
});

test("Ложки, диапазоны и неизвестные количества требуют явного уточнения", () => {
  for (const quantity of ["1 ст. л.", null, "100–200 мл","по вкусу"]) {
    const quote = {price:"25",size:"100"};
    assert.equal(lib.lineCost(row(quantity),quote),null);
    assert.deepEqual(check(lib.lineCost(row(quantity),{...quote,need:"25",unit:"г"})), [1n,2500n,625n]);
  }
});

test("Неизвестная цена отличается от бесплатного товара", () => {
  for (const v of ["", "NaN", "1.005", "-1", "3e2","1.2.3","Infinity"]) assert.equal(cost("1 г","20",v),null);
  assert.equal(cost("2 шт","0.1","30"),null);
  assert.equal(cost("2 г","0","30"),null);
  assert.equal(cost("2 г","1","0").pay,0n);
  assert.equal(lib.estimate([row("3 шт")],{},"").pay,null);
  assert.equal(lib.rubles(10000005n),"100 000,05 ₽");
});

test("Бюджет сравнивается с чеком, а не с долей. Неполные цены не обещают экономию", () => {
  const rows = lib.rowsFor([item("рис","10 г"),item("гречка","1 г")], []);
  const q = {price:"100",size:"500"};
  const partial = { [rows[0].key]:q };
  const full = { ...partial, [rows[1].key]:q };
  assert.match(lib.estimate(rows,partial,"300").message, /заполните/);
  assert.match(lib.estimate(rows,partial,"80").message, /минимум на 20 ₽/);
  assert.match(lib.estimate(rows,full,"210").message, /Остаётся 10 ₽/);
  assert.match(lib.estimate(rows,full,"200").message, /Ровно/);
  assert.match(lib.estimate(rows,full,"190").message, /Выше бюджета на 10 ₽/);
  assert.match(lib.estimate(rows,full,"abc").message, /рублях/);
});

test("Панель пересчитывает покупки после отметки и скрывает сравнение неполной недели", () => {
  const slots = [];
  let i;
  const hooks = { ...React, useState(value) {
    const j = i++;
    if (!(j in slots)) slots[j] = value;
    return [slots[j], update => { slots[j] = typeof update === "function" ? update(slots[j]) : update; }];
  }};
  const Cost = load("ShoppingCost.tsx", {react:hooks, "./shopping-cost":lib}).default;
  const props = { ingredients:[item("рис","10 г"),item("груша","1 шт")], marks:[false,false] };
  const draw = () => { i = 0; return Cost(props); };
  const html = () => renderToStaticMarkup(draw());
  const walk = el => Array.isArray(el) ? el.flatMap(walk) : React.isValidElement(el) ? [el,...walk(el.props.children)] : [];
  function enter(index,value) {
    const node = walk(draw()).filter(n=>n.type==="input")[index];
    node.props.onChange({target:{value}});
  }
  enter(2,"350"); enter(3,"100"); enter(4,"90");
  assert.match(html(),/Без расчёта: 1/);
  props.marks[1]=true;
  assert.match(html(),/Остаётся 260 ₽/);
  props.incomplete = true;
  assert.match(html(),/Пропущены/);
  assert.doesNotMatch(html(),/Остаётся/);
  walk(draw()).find(n=>n.type==="button").props.onClick();
  assert.match(html(),/нет данных/);
});
