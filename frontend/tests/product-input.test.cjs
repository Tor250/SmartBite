const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");
const source = readFileSync(path.join(__dirname, "../app/product-input.ts"), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 } }).outputText;

function load(api) {
  const values = {};
  vm.runInNewContext(compiled, { exports: values, require: () => ({ api }) });
  return values;
}

test("Пустые необязательные продукты не вызывают API", async () => {
  const values = load(() => { throw Error("unexpected"); });
  const result = await values.parseProductInput(" \n ");
  assert.equal(result.method, "empty");
  assert.deepEqual(Array.from(result.products), []);
});

test("Многословный ввод передаётся серверному разбору целиком, сигнал отмены сохраняется", async () => {
  const requests = [];
  const controller = new AbortController();
  const values = load(async (url, init) => {
    requests.push({ url, init });
    return { products: ["куриная грудка", "рис"], method: "dictionary" };
  });
  const result = await values.parseProductInput("куриная грудка рис", controller.signal);
  assert.deepEqual(Array.from(result.products), ["куриная грудка", "рис"]);
  assert.equal(requests[0].url, "/api/products/parse");
  assert.equal(requests[0].init.method, "POST");
  assert.deepEqual(JSON.parse(requests[0].init.body), { text: "куриная грудка рис" });
  assert.equal(requests[0].init.signal, controller.signal);
});

test("Неоднозначный ввод сохраняет понятную ошибку, запасного дробления по словам нет", async () => {
  const error = Error("Разделите продукты запятыми.");
  let attempts = 0;
  const values = load(async () => { attempts += 1; throw error; });
  await assert.rejects(values.parseProductInput("неизвестный соус рис"), (caught) => caught === error);
  assert.equal(attempts, 1);
});

test("Разбор с явными разделителями возвращается без переименования продуктов", async () => {
  const products = ["соус неизвестной марки", "рис"];
  const values = load(async () => ({ products, method: "separators" }));
  assert.equal((await values.parseProductInput("соус неизвестной марки, рис")).products, products);
});
