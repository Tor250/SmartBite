const path = require("node:path");
const { fileURLToPath } = require("node:url");
const { lstatSync, realpathSync } = require("node:fs");

const ROOT = path.resolve(__dirname, "..");
const CLASSES = new Set(["AssertionError", "TypeError", "ReferenceError", "RangeError", "SyntaxError", "Error"]);
const SYMBOLS = ["TextEncoder", "TextDecoder", "Headers", "Request", "Response", "FormData", "Blob", "crypto", "window", "document", "navigator", "performance", "process", "setTimeout", "clearTimeout", "setInterval", "clearInterval", "structuredClone", "Buffer", "URL", "URLSearchParams", "AbortController", "AbortSignal"];
const PROPERTIES = new Set(["children", "default", "mode", "source", "token", "id", "map", "get", "name", "call", "preferences", "products", "current", "createElement", "useState"]);

function location(filename, line) {
  if (typeof filename !== "string") return null;
  const absolute = filename.startsWith("file://") ? fileURLToPath(filename) : path.resolve(filename);
  const relative = path.relative(ROOT, absolute).split(path.sep).join("/");
  if (!/^(?:app|tests)\/[A-Za-z0-9_.()/\[\]-]+\.(?:cjs|js|tsx|ts)$/.test(relative)) return null;
  const number = Number(line);
  if (!Number.isSafeInteger(number) || number < 1 || number > 1000000) return null;
  try {
    if (!lstatSync(absolute).isFile() || realpathSync(absolute) !== absolute) return null;
  } catch { return null; }
  return { file: "frontend/" + relative, line: number };
}

function annotation(data) {
  try {
    let error = data?.details?.error;
    for (let depth = 0; depth < 5 && error?.cause; depth++) error = error.cause;
    const kind = CLASSES.has(error?.name) ? error.name : "TestFailure";
    let target = location(data?.file, data?.line);
    const stack = typeof error?.stack === "string" ? error.stack : "";
    for (const frame of stack.split("\n")) {
      const tail = frame.split(ROOT + path.sep)[1];
      const match = tail?.match(/^(.+?\.(?:cjs|js|tsx|ts)):(\d+):\d+/);
      const candidate = match && location(path.join(ROOT, match[1]), match[2]);
      if (candidate) { target = candidate; break; }
    }
    target ||= { file: "frontend/tests/ci-errors-reporter.cjs", line: 1 };
    const message = typeof error?.message === "string" ? error.message : "";
    const missing = SYMBOLS.find((value) => message === value + " is not defined");
    const read = message.match(/^Cannot read properties of (?:undefined|null) \(reading '([A-Za-z][A-Za-z0-9_]{0,40})'\)$/)?.[1];
    const property = PROPERTIES.has(read) ? read : null;
    const number = Number.isSafeInteger(data?.testNumber) && data.testNumber > 0 ? data.testNumber : 0;
    const hint = missing ? " missing=" + missing : property ? " property=" + property : "";
    return `::error file=${target.file},line=${target.line},title=Frontend ${kind}::TEST_FAILURE #${number} ${kind}${hint}\n`;
  } catch {
    return "::error file=frontend/tests/ci-errors-reporter.cjs,line=1::TEST_FAILURE_DIAGNOSTIC_UNAVAILABLE\n";
  }
}

// Родительский reporter пишет команды без TAP-префикса; тексты ошибок, имена тестов и env не копируются.
module.exports = async function* ciErrors(source) {
  for await (const event of source) {
    if (event.type === "test:fail") yield annotation(event.data);
  }
};
