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

const photos = load("photo-input.ts");
const mod = load("serving-card.ts", {"./photo-input": photos});
const data = {title:"Рис с томатом",minutes:20,steps:4};
test("Центральный кадр без растяжения, защита от слишком больших изображений", () => {
  assert.deepEqual(mod.centerCrop(800,1200),[0,300,800,600]);
  assert.deepEqual(mod.centerCrop(1600,900),[200,0,1200,900]);
  for (const [w,h] of [[0,100],[12000,100],[8000,4000],[0.2,0.2]]) assert.throws(() => mod.centerCrop(w,h));
});

test("Не больше трёх строк, нет управляющих символов и разрыва суррогатных пар", () => {
  const fits = s => [...s].length <= 6;
  assert.deepEqual(mod.linesFor("Рис\n с \u202eтоматами",fits), ["Рис с","томата","ми"]);
  const lines = mod.linesFor("🍏".repeat(26),fits);
  assert.equal(lines.length,3);
  assert.deepEqual(lines,["🍏".repeat(6),"🍏".repeat(6),"🍏".repeat(5)+"…"]);
});

const photo = new Blob([Uint8Array.of(255,216,255,224,0,4,0,0,255,192,0,11,8,2,0,4,0,1,1,0,0)],{type:"image/jpeg"});
function fixture(fail) {
  let closed = 0;
  const texts = [], encodes = [];
  const ctx = {
    measureText: line => ({ width: line.length * 22 }), fillText: s => texts.push(s), fillRect() {},
    drawImage(_src,...opts) { assert.deepEqual(opts,[0,0,800,600,60,126,960,720]); },
  };
  const maker = load("serving-card.ts", {"./photo-input": photos}, {
    document: { createElement: () => ({ getContext: () => fail ? null : ctx,
      toBlob(done,type) { encodes.push(type); done(new Blob(["new image"],{type})); } }) },
    createImageBitmap: async () => ({width:800,height:600,close(){ closed++; }}),
  });
  return {maker,texts,encodes,closed:()=>closed};
}

test("Рисуем только публичные поля и новый JPEG, не исходный файл", async () => {
  const f = fixture();
  const result = await f.maker.makeCover(photo,{...data,notes:"PRIVATE",minutes:null},"paper",new AbortController().signal);
  assert.equal(f.closed(),1); assert.deepEqual(f.encodes,["image/jpeg"]);
  assert.ok(result !== photo && result.type === "image/jpeg");
  assert.ok(f.texts.includes(data.title));
  assert.doesNotMatch(f.texts.join("|"), /PRIVATE|мин|undefined|null/);
});
test("При отмене, неверном формате или сбое освобождаем кадр, не делая файл", async () => {
  const f = fixture(true);
  const c = new AbortController();
  await assert.rejects(f.maker.makeCover(photo,data,"olive",c.signal));
  await assert.rejects(f.maker.makeCover(new Blob(["fake"]),data,"olive",c.signal));
  c.abort(); await assert.rejects(f.maker.makeCover(photo,data,"olive",c.signal));
  assert.equal(f.closed(),1); assert.equal(f.encodes.length,0);
});

function editor() {
  let index = 0, effect, cleanup, deps, finish;
  const slots = [], log = [];
  const hooks = { ...React,
    useState(value) { const i = index++; if (!(i in slots)) slots[i] = value;
      return [slots[i], v => { slots[i] = v; }]; },
    useEffect(fn, next) {
      if (!deps || next.some((val,i) => val !== deps[i])) {
        effect = () => { cleanup?.(); cleanup = fn(); }; deps = next;
      }
    },
  };
  const Form = load("ServingCard.tsx",{react:hooks, "./serving-card":{
    makeCover: () => new Promise(resolve => { finish = resolve; }),
  }},{URL: { createObjectURL() { log.push("create"); return "blob:test"; },
    revokeObjectURL(url) { log.push(url); } }}).default;
  function walk(node) {
    if (Array.isArray(node)) return node.flatMap(walk);
    return React.isValidElement(node) ? [node,...walk(node.props.children)] : [];
  }
  function get(type) {
    index = 0; const nodes = walk(Form(data)); effect?.(); effect=undefined;
    return nodes.find(n => n.type === type);
  }
  return {log,get, toggle:()=>get("button").props.onClick(),
    async finish() { finish(photo); await Promise.resolve(); },
    choose() { get("input").props.onChange({target:{files:[photo]}}); get("input"); },
  };
}

test("Закрытие редактора прекращает использование ссылки и отбрасывает запоздалый кадр", async () => {
  for (const late of [false,true]) {
    const e = editor(); e.toggle(); e.choose();
    if (!late) {
      await e.finish();
      assert.equal(e.get("a").props.download, "smartbite.jpg");
      assert.equal(e.get("img").props.src, "blob:test");
    }
    e.toggle(); assert.equal(e.get("a"),undefined);
    if (late) await e.finish();
    assert.deepEqual(e.log, late ? [] : ["create","blob:test"]);
  }
});
