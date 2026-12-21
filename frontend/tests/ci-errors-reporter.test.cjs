const assert = require("node:assert/strict");
const { test } = require("node:test");
const { mkdtempSync, writeFileSync, rmSync } = require("node:fs");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const reporter = require("./ci-errors-reporter.cjs");

async function output(events) {
  const chunks = [];
  for await (const value of reporter(events)) chunks.push(value);
  return chunks.join("");
}
function failed(error, changes = {}) {
  return { type: "test:fail", data: { file: __filename, line: 20, testNumber: 3,
    name: "НЕ_КОПИРОВАТЬ_ИМЯ_ТЕСТА", details: { error }, ...changes } };
}

test("Успешные тесты и произвольный stdout не становятся аннотациями", async () => {
  assert.equal(await output([{ type: "test:pass", data: {} },
    { type: "test:stdout", data: { message: "НЕ_КОПИРОВАТЬ_СООБЩЕНИЕ" } }]), "");
});
test("Аннотация содержит публичную строку и класс, без текста ошибки и имени теста", async () => {
  const error = new Error("НЕ_КОПИРОВАТЬ_ОШИБКУ");
  error.name = "AssertionError";
  error.stack = `AssertionError: НЕ_КОПИРОВАТЬ_ОШИБКУ\n at ${__filename}:44:2`;
  const value = await output([failed(error)]);
  assert.match(value, /^::error file=frontend\/tests\/ci-errors-reporter\.test\.cjs,line=44,title=Frontend AssertionError::/);
  assert.doesNotMatch(value, /НЕ_КОПИРОВАТЬ/);
});
test("Разворачивается cause, а отсутствующий стандартный API передаётся закрытым именем", async () => {
  const cause = new ReferenceError("TextEncoder is not defined");
  cause.stack = `ReferenceError: TextEncoder is not defined\n at ${path.resolve(__dirname, "../app/Workspace.tsx")}:64:3`;
  const value = await output([failed(new Error("НЕ_КОПИРОВАТЬ", { cause }))]);
  assert.match(value, /file=frontend\/app\/Workspace\.tsx,line=64/);
  assert.match(value, /ReferenceError missing=TextEncoder/);
  assert.doesNotMatch(value, /НЕ_КОПИРОВАТЬ/);
});
test("Путь с обходом каталога и метаданные с управляющими символами не создают команд", async () => {
  const error = { name: "Error\n::warning::INJECT", message: "НЕ_КОПИРОВАТЬ", stack: "" };
  const value = await output([failed(error, { file: path.resolve(__dirname, "../../outside-secret.cjs"), line: "1\n::warning::INJECT", testNumber: "99\nINJECT" })]);
  assert.equal(value.split("\n").filter(Boolean).length, 1);
  assert.match(value, /file=frontend\/tests\/ci-errors-reporter\.cjs,line=1,title=Frontend TestFailure/);
  assert.doesNotMatch(value, /INJECT|outside-secret|НЕ_КОПИРОВАТЬ/);
  error.stack = `Error\n at ${path.resolve(__dirname, "../app/PRIVATE_PATH_MARKER.ts")}:1:1`;
  const fabricated = await output([failed(error)]);
  assert.doesNotMatch(fabricated, /PRIVATE_PATH_MARKER|INJECT/);
});
test("Циклический cause ограничен, неизвестное свойство не раскрывается", async () => {
  const error = new TypeError("Cannot read properties of undefined (reading 'НЕ_КОПИРОВАТЬ')");
  error.cause = error;
  error.stack = "";
  const value = await output([failed(error)]);
  assert.match(value, /TypeError/);
  assert.doesNotMatch(value, /НЕ_КОПИРОВАТЬ/);
});
test("Настоящий Node runner сохраняет exit 1 и выводит закрытую команду без TAP-префикса", () => {
  const directory = mkdtempSync(path.join(tmpdir(), "smartbite-reporter-"));
  try {
    const fixture = path.join(directory, "fixture.cjs");
    writeFileSync(fixture, 'const {test}=require("node:test");const assert=require("node:assert/strict");test("PRIVATE_FIXTURE_NAME",()=>{console.error("::error::PRIVATE_FIXTURE_MESSAGE");assert.fail("PRIVATE_FIXTURE_MESSAGE");});\n');
    const result = spawnSync(process.execPath, ["--test", "--test-reporter=tap", "--test-reporter-destination=stdout",
      "--test-reporter=" + path.join(__dirname, "ci-errors-reporter.cjs"), "--test-reporter-destination=stderr", fixture],
    { encoding: "utf8", timeout: 5000, env: {} });
    assert.equal(result.status, 1);
    assert.match(result.stdout, /not ok/);
    assert.match(result.stdout, /# ::error::PRIVATE_FIXTURE_MESSAGE/);
    assert.match(result.stderr, /^::error/m);
    assert.doesNotMatch(result.stderr, /PRIVATE_FIXTURE|# ::error/);
  } finally {
    rmSync(directory, { recursive: true, force: false });
  }
});
