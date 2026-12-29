const test = require("node:test");
const assert = require("node:assert/strict");
const React = require("react");
const ts = require("typescript");
const path = require("node:path");
const { readFileSync } = require("node:fs");

function load(name, deps = {}, globals = {}) {
  const src = readFileSync(path.join(__dirname, "../app", name), "utf8");
  const code = ts.transpileModule(src, { fileName: name, compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const exports = {};
  new Function("exports", "require", ...Object.keys(globals), code)(exports, n => deps[n] || require(n), ...Object.values(globals));
  return exports;
}


const lib = load("receipt-lines.ts");
const input = "Рис 800 г 99,90 ₽\nТворог 5% 0,25 кг 109.20\nЯйца 10 шт. 152 руб.\nМолоко 2,5% 0.9 л 95.00\nИТОГО 456.10";
const selected = () => lib.readReceipt(input).rows.map(r => ({ ...r,selected:true }));

test("Одна упаковка в строке, десятичные единицы и цена в копейках, выбор пуст", () => {
  const {rows,skipped} = lib.readReceipt(input);
  assert.equal(skipped,1);
  assert.deepEqual(rows.map(r => [r.name,r.size,r.unit,r.price,r.selected]), [
    ["Рис","800","г","99,90",false], ["Творог 5%","250","г","109,20",false],
    ["Яйца","10","шт","152",false], ["Молоко 2.5%","900","мл","95,00",false],
  ]);
  assert.equal(lib.selection(rows,"",[],true),null);
});

test("Не принимаем служебные поля, номера, несколько цен, скидки или неизвестную меру", () => {
  for (const raw of ["Карта 1 шт 50", "Кассир 2 шт 100", "Скидка 1 шт 3.40", "Печенье 200 г 60.00 - 10",
    "Рис 1 кг 75.00 × 2", "Молоко 1 л 77.99 67.99", "Яйца 1 уп 88.00", "1. Рис 800 г 35 ₽",
    "Хлеб 500 г 95.999", "Кофе 500 г 0", "Соль 100 г -5", "Телефон 55555555555", "https://example.test/ 2 г 1.01"]) {
    assert.equal(lib.readReceipt(raw).rows.length,0,raw);
  }
  assert.equal(lib.readReceipt("1\n".repeat(61)),null);
  assert.equal(lib.readReceipt("а".repeat(5001)),null);
});

test("В запас попадают только названия без повторов, в прайс — цены без затирания прежних", () => {
  const rows = selected();
  assert.equal(lib.selection(rows,"Рис, лук",[],false).stock,"Рис, лук, Творог 5%, Яйца, Молоко 2.5%");
  const costs = lib.selection(rows,"",[{name:"",size:"",unit:"г",price:""}],true);
  assert.equal(costs.prices.length,4);
  assert.deepEqual(costs.prices[0],{name:"Рис",size:"800",unit:"г",price:"99,90"});
  assert.equal(lib.selection(rows,"",costs.prices,true),null);
  assert.equal(lib.selection(rows,"",Array(9).fill({ name:"Не рис" }),true),null);
  assert.equal(lib.selection(rows,"я".repeat(4000),[],false),null);
  assert.equal(lib.selection([...rows,rows[0]],"",[],true),null);
});

test("Вставка не отправляет чек сама по себе, подтверждается только явно отмеченная позиция", () => {
  const values = [], applied = [];
  let i;
  const react = { ...React, useState(initial) { const j=i++; if (!(j in values)) values[j]=initial;
    return [values[j],value=>{ values[j]=value; }]; } };
  const Form = load("ReceiptLines.tsx",{react,"./receipt-lines":lib}).default;
  const flatten = node => Array.isArray(node) ? node.flatMap(flatten)
    : React.isValidElement(node) ? [node,...flatten(node.props.children)] : [];
  function nodes() { i=0; return flatten(Form({ pricing:true,stock:"",prices:[],onApply:x=>applied.push(x) })); }
  nodes().find(x=>x.type==="button").props.onClick();
  nodes().find(x=>x.type==="textarea").props.onPaste({preventDefault(){},clipboardData:{
    getData:()=>input+"\nPRIVATE_CONTACT"}});
  assert.equal(applied.length,0);
  assert.doesNotMatch(JSON.stringify(values),/PRIVATE_CONTACT/);
  const submit = () => nodes().find(x=>x.props.children==="Перенести цены");
  assert.ok(submit().props.disabled);
  nodes().find(x=>x.props.type==="checkbox").props.onChange();
  nodes().find(x=>x.props.type==="text").props.onChange({target:{value:"Рис белый"}});
  submit().props.onClick();
  assert.deepEqual(applied,[{ stock:"", prices:[{name:"Рис белый",unit:"г",size:"800",price:"99,90"}] }]);
  assert.equal(submit(),undefined);
});
