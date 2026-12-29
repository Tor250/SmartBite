const test = require("node:test");
const assert = require("node:assert/strict");
const React = require("react");
const ts = require("typescript");
const path = require("node:path");
const { readFileSync } = require("node:fs");

function load(name, deps = {}) {
  const src = readFileSync(path.join(__dirname, "../app", name), "utf8");
  const code = ts.transpileModule(src, { fileName: name, compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText;
  const exports = {};
  new Function("exports", "require", code)(exports, n => deps[n] || require(n));
  return exports;
}
const lib = load("photo-input.ts");

test("В кадре только размеры и RGB в порядке строк", () => {
  const pixels = Uint8ClampedArray.of(10,20,30,255,40,50,60,255);
  assert.deepEqual([...new Uint8Array(lib.frame(1,2,pixels))], [0,1,0,2,10,20,30,40,50,60]);
  for (const [w, h] of [[0,2],[1,1],[513,1],[-1,2],[1.5,2]]) assert.throws(() => lib.frame(w,h,pixels));
});

test("Настоящий заголовок и размеры проверяются до декодирования", () => {
  const jpeg = Uint8Array.of(255,216,255,224,0,4,0,0,255,192,0,11,8,2,0,4,0,1,1,0,0);
  assert.deepEqual(lib.checkHeader("image/jpeg", jpeg.buffer), [512,256]);
  const png = new Uint8Array(24);
  png.set([137,80,78,71,13,10,26,10,0,0,0,13,73,72,68,82,0,0,1,0,0,0,0,128]);
  assert.deepEqual(lib.checkHeader("image/png", png.buffer), [256,128]);
  assert.throws(() => lib.checkHeader("image/jpeg", png.buffer));
  png[16] = 4;
  assert.throws(() => lib.checkHeader("image/png", png.buffer));
  assert.throws(() => lib.checkHeader("image/svg+xml", jpeg.buffer));
});

test("Проверка формата и размера не требует передачи фото", async () => {
  const signal = new AbortController().signal;
  await assert.rejects(lib.prepare({size:11000000}, signal), /size/);
  await assert.rejects(lib.prepare(new Blob(["bad"], {type:"image/png"}), signal));
});

test("Добавление не стирает запас и игнорирует дубликаты", () => {
  const before = "творог,  Морковь";
  assert.deepEqual(lib.mergedProducts(before, "морковь, Свёкла; СВЕКЛА\nрис"), {
    value: before + ", Свёкла, рис", count: 2,
  });
  assert.ok(lib.mergedProducts(before, "творог").error);
  assert.ok(lib.mergedProducts("а".repeat(3998), "рис").error);
  assert.equal(lib.mergedProducts("", "овсяные хлопья").value, "овсяные хлопья");
});

function nodes(el) {
  if (Array.isArray(el)) return el.flatMap(nodes);
  return React.isValidElement(el) ? [el, ...nodes(el.props.children)] : [];
}
function panel() {
  let index = 0, pending, stop;
  const slots = [], calls = [], edits = [];
  const hooks = { ...React,
    useRef(value) { const i = index++; return slots[i] ??= { current: value }; },
    useState(value) {
      const i = index++;
      if (!(i in slots)) slots[i] = value;
      return [slots[i], next => { slots[i] = next; }];
    },
    useEffect(fn) { stop ??= fn(); },
  };
  const Photo = load("PhotoInput.tsx", { react: hooks,
    "./api": { ApiError: Error, api(path, init, token) {
      calls.push({path,init,token});
      return new Promise(resolve => { pending = resolve; });
    } },
    "./photo-input": { ...lib, prepare: async () => ({width:1,height:1,data:Uint8ClampedArray.of(1,2,3,255)}) },
  }).default;
  const session = {valid:true};
  const props = {products:"рис", token:"test", current:()=>session.valid, onChange:v=>edits.push(v)};
  function find(type, text) {
    index = 0;
    return nodes(Photo(props)).find(n => n.type === type && (!text || n.props.children === text));
  }
  return {calls, edits, props, session, find, stop:()=>stop(), finish:()=>pending({products:["лук","рис"]}),
    click: text => find("button", text).props.onClick(),
    async choose() {
      find("button","Добавить по фото").props.onClick();
      find("input").props.onChange({target:{files:[{}]}});
      await Promise.resolve();
    },
  };
}

test("Выбор не отправляет снимок, результат ждёт правки и явного добавления", async () => {
  const p = panel();
  await p.choose();
  assert.equal(p.calls.length, 0);
  const send = p.find("button","Отправить в Gemini и распознать");
  send.props.onClick(); send.props.onClick();
  assert.equal(p.calls.length, 1);
  assert.equal(p.calls[0].path, "/api/products/photo");
  assert.deepEqual([...new Uint8Array(p.calls[0].init.body)], [0,1,0,1,1,2,3]);
  p.finish(); await Promise.resolve();
  assert.deepEqual(p.edits, []);
  assert.equal(p.find("textarea").props.value, "лук, рис");
  p.find("textarea").props.onChange({target:{value:"морковь"}});
  p.props.products = "рис, яйца";
  p.click("Добавить к продуктам");
  assert.deepEqual(p.edits, ["рис, яйца, морковь"]);
  assert.equal(p.calls.length, 1);
});

for (const why of ["смена аккаунта", "отмена", "выход"]) {
  test("Поздний ответ отбрасывается: " + why, async () => {
    const p = panel();
    await p.choose(); p.click("Отправить в Gemini и распознать");
    if (why === "смена аккаунта") p.session.valid = false;
    else if (why === "отмена") p.click("Отменить");
    else p.stop();
    p.finish(); await Promise.resolve();
    assert.equal(p.find("textarea"), undefined);
    assert.deepEqual(p.edits, []);
    assert.ok(p.calls[0].init.signal.aborted);
  });
}
