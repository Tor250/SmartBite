/** Выгрузка только закрытого набора агрегатов уже загруженного отчёта. */
import type { Report } from "./OperationsReport";

export type OperationsSnapshot = { owner: string; query: string; revision: number; report: Report };
export type OperationsContext = { owner: string; query: string; revision: number; loading: boolean; error: string };

export function visibleOperationsReport(snapshot: OperationsSnapshot | null, current: OperationsContext): Report | null {
  if (!snapshot || current.loading || current.error || !current.owner) return null;
  return snapshot.owner === current.owner && snapshot.query === current.query && snapshot.revision === current.revision
    ? snapshot.report : null;
}

type Cell = string | number | null | undefined;
type Summary = Report["totals"];
type Metric = Exclude<keyof Summary, "outcomes">;
const INVALID_REPORT = "Не удалось подготовить CSV: структура отчёта не поддерживается.";

const summaryMetrics: readonly [Metric, string][] = [
  ["operations", "операций"], ["requests", "запросов"], ["successful_requests", "запросов"],
  ["successes", "операций"], ["success_rate", "доля 0–1"],
  ["provider_calls", "вызовов"], ["provider_attempts", "HTTP-попыток"], ["retries", "повторов"],
  ["recovered_requests", "запросов"], ["http_429", "ответов"], ["http_503", "ответов"],
  ["pending_attempts", "HTTP-попыток"], ["latency_p50_ms", "мс"], ["latency_p95_ms", "мс"],
  ["input_tokens", "токенов"], ["output_tokens", "токенов"], ["thought_tokens", "токенов"],
  ["total_tokens", "токенов"], ["input_token_calls", "вызовов"], ["output_token_calls", "вызовов"],
  ["unknown_input_calls", "вызовов"], ["unknown_output_calls", "вызовов"], ["estimated_cost", "не рассчитана"],
];
const operationCodes = ["generate", "clarify", "adjust", "replace", "ai_review"];
const modeCodes = ["from_products", "preferences"];
const providerCodes = ["gemini", "qwen", "demo", "custom"];
const outcomeCodes = [
  "success", "refused", "validation_rejected", "provider_http", "network", "timeout", "busy", "cancelled",
  "invalid_json", "invalid_response", "check_unavailable", "provider_response", "internal_error",
];
const equipmentCodes = [
  "pan", "pot", "stove", "oven", "microwave", "no_heat", "multicooker", "air_fryer",
  "cookware", "baking", "appliance", "utensil", "other",
];
const marks = ["1", "2", "3", "4", "5"];

/** Все ячейки заключены в кавычки; потенциальная формула остаётся текстом. */
export function csvCell(value: Cell): string {
  let text = value == null ? "нет данных" : String(value);
  if (typeof value !== "number" && /^[\u0000-\u0020\u00a0\u200b-\u200f\u202a-\u202e\u2060\ufeff]*[=+\-@]/u.test(text)) {
    text = "'" + text;
  }
  return '"' + text.replace(/"/g, '""') + '"';
}

function number(value: unknown): number | null {
  if (value == null) return null;
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) throw new Error(INVALID_REPORT);
  return value;
}

function code(value: string, allowed: readonly string[]): string {
  if (!allowed.includes(value)) throw new Error(INVALID_REPORT);
  return value;
}

function day(value: string): string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value) || !Number.isFinite(Date.parse(value))) {
    throw new Error(INVALID_REPORT);
  }
  if (new Date(value).toISOString().slice(0, 10) !== value) throw new Error(INVALID_REPORT);
  return value;
}

function timestamp(value: string | null | undefined): string | null {
  if (value == null) return null;
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(value)
      || !Number.isFinite(Date.parse(value))) throw new Error(INVALID_REPORT);
  return value;
}

function timezone(value: string): string {
  if (typeof value !== "string" || value.length > 80 || !/^[A-Za-z0-9_+/-]+$/.test(value)) throw new Error(INVALID_REPORT);
  try { new Intl.DateTimeFormat("ru", { timeZone: value }); }
  catch { throw new Error(INVALID_REPORT); }
  return value;
}

export function operationsCsvFile(report: Report): { filename: string; content: string } {
  const start = day(report.start_date), end = day(report.end_date), zone = timezone(report.timezone);
  if (start > end) throw new Error(INVALID_REPORT);
  const rows: Cell[][] = [["раздел", "операция", "режим", "поставщик", "категория", "метрика", "значение", "единица"]];
  const add = (section: string, metric: string, value: Cell, unit = "", operation = "", mode = "", provider = "", category = "") => {
    rows.push([section, operation, mode, provider, category, metric, value, unit]);
  };
  add("метаданные", "start_date", start, "включительно");
  add("метаданные", "end_date", end, "включительно");
  add("метаданные", "timezone", zone);
  add("метаданные", "period", report.period == null ? null : code(report.period, ["today", "7d", "30d", "custom"]));
  add("метаданные", "start_utc", timestamp(report.start_utc), "включительно");
  add("метаданные", "end_utc_exclusive", timestamp(report.end_utc_exclusive), "не включительно");
  add("метаданные", "retention_days", number(report.retention_days), "дней");
  add("метаданные", "first_record_at", timestamp(report.first_record_at));

  function appendSummary(section: string, summary: Summary, operation = "", mode = "", provider = "") {
    for (const [metric, unit] of summaryMetrics) {
      add(section, metric, number(summary[metric]), unit, operation, mode, provider);
    }
    for (const [outcome, count] of Object.entries(summary.outcomes).sort(([a], [b]) => a.localeCompare(b))) {
      add(section, "outcome", number(count), "исходов", operation, mode, provider, code(outcome, outcomeCodes));
    }
  }
  appendSummary("итоги", report.totals);
  for (const group of report.by_operation) {
    appendSummary("операции", group, code(group.operation, operationCodes), code(group.mode, modeCodes), code(group.provider, providerCodes));
  }
  for (const [mark, count] of Object.entries(report.requested_difficulty || {}).sort(([a], [b]) => a.localeCompare(b))) {
    add("настройки_общие", "requested_difficulty", number(count), "запросов", "", "", "", code(mark, marks));
  }
  for (const [equipment, count] of Object.entries(report.equipment || {}).sort(([a], [b]) => a.localeCompare(b))) {
    add("настройки_общие", "equipment", number(count), "выборов", "", "", "", code(equipment, equipmentCodes));
  }
  for (const group of report.settings_by_mode) {
    const mode = code(group.mode, modeCodes);
    add("настройки", "requests", number(group.requests), "запросов", "", mode);
    add("настройки", "equipment_not_specified", number(group.equipment_not_specified), "запросов", "", mode);
    group.difficulty_ranges.forEach((range, index) => {
      const category = "диапазон_" + (index + 1);
      add("настройки", "minimum", number(range.minimum), "1–5", "", mode, "", category);
      add("настройки", "maximum", number(range.maximum), "1–5", "", mode, "", category);
      add("настройки", "requests", number(range.requests), "запросов", "", mode, "", category);
    });
    for (const [equipment, count] of Object.entries(group.equipment).sort(([a], [b]) => a.localeCompare(b))) {
      add("настройки", "equipment", number(count), "выборов", "", mode, "", code(equipment, equipmentCodes));
    }
  }
  if (report.repeat_presentations) {
    for (const key of ["one_or_more", "two_or_more", "three_or_more", "multiple_days"] as const) {
      add("повторные_показы", key, number(report.repeat_presentations[key]), "аккаунтов");
    }
    add("пояснения", "repeat_presentations", "Подтверждённые показы новых подборов по местным дням периода. Без гостей и доработок. Группы пересекаются; не D7");
  }
  const activity = report.product_activity;
  for (const metric of ["presented", "saved", "rated", "share_created", "liked", "suitable"] as const) {
    add("действия", metric, number(activity[metric]), "действий");
  }
  for (const metric of ["taste", "clarity"] as const) {
    const score = activity[metric];
    add("оценки", "count", number(score.count), "значений", "", "", "", metric);
    add("оценки", "mean", number(score.mean), "1–5", "", "", "", metric);
    for (const [mark, count] of Object.entries(score.distribution).sort(([a], [b]) => a.localeCompare(b))) {
      add("оценки", "distribution", number(count), "значений", "", "", "", metric + "_" + code(mark, marks));
    }
  }
  // Это объёмы разных действий, не конверсия одной группы. Суммы токенов не пересчитываются.
  add("пояснения", "success_rate", "Успешные запросы / все принятые запросы подбора и доработки", "доля 0–1");
  add("пояснения", "latency", "Серверное выполнение; не время показа в браузере");
  add("пояснения", "activity", "Объёмы действий по их времени, не конверсия одной группы");
  add("пояснения", "tokens", "Только полученные значения; неизвестные не заменяются нулём");
  return {
    filename: "smartbite-operations-" + start + "-" + end + ".csv",
    content: "\ufeff" + rows.map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n",
  };
}

/** Скачивание вызывается только явной кнопкой; файл не отправляется на сервер. */
export function downloadOperationsCsv(report: Report): void {
  const file = operationsCsvFile(report);
  const blob = new Blob([file.content], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  let link: HTMLAnchorElement | null = null;
  try {
    link = document.createElement("a");
    link.href = url;
    link.download = file.filename;
    document.body.appendChild(link);
    link.click();
  } finally {
    link?.remove();
    // Отложенный отзыв не мешает браузеру начать скачивание.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
