export type FeedbackKind = "feedback" | "problem";

export type FeedbackContext = {
  input?: Record<string, unknown>;
  requestId?: string;
  errorCode?: string;
  status?: number;
  occurredAt?: string;
};

export type FeedbackPayload = {
  kind: FeedbackKind;
  comment: string;
  request_id?: string;
  error_code?: string;
  http_status?: number;
  occurred_at?: string;
  input?: Record<string, unknown>;
};

export const FEEDBACK_COMMENT_LIMIT = 2000;
const CODE = /^[A-Za-z0-9._-]{1,64}$/;
const TEXT_LIMITS = { products_text: 4000, description: 1000, request_context: 1000, instruction: 1000 } as const;
const LIST_LIMITS = { products: 100, preferences: 100, exclusions: 100, equipment: 80 } as const;
const LIST_COUNTS = { products: 40, preferences: 30, exclusions: 30, equipment: 12 } as const;
const MAX_INPUT_BYTES = 16_384;
const sliceText = (text: string, limit: number) => Array.from(text).slice(0, limit).join("");
const INPUT_FIELDS = new Set([
  ...Object.keys(TEXT_LIMITS), ...Object.keys(LIST_LIMITS),
  "difficulty_min", "difficulty_max", "ai_review_enabled",
]);

// Разрешены только явные вводные; неизвестные поля и вложенные объекты не копируются.
export function feedbackInput(value: unknown): Record<string, unknown> | undefined {
  if (!value || typeof value !== "object" || Array.isArray(value)) return undefined;
  const source = value as Record<string, unknown>;
  const input: Record<string, unknown> = {};
  const truncated = new Set<string>();
  for (const [field, limit] of Object.entries(TEXT_LIMITS)) {
    const text = source[field];
    if (typeof text !== "string") continue;
    input[field] = sliceText(text, limit);
    if (Array.from(text).length > limit) truncated.add(field);
  }
  for (const [field, limit] of Object.entries(LIST_LIMITS)) {
    const values = source[field];
    if (!Array.isArray(values)) continue;
    const strings = values.filter((item): item is string => typeof item === "string");
    const count = LIST_COUNTS[field as keyof typeof LIST_COUNTS];
    input[field] = strings.slice(0, count).map((item) => sliceText(item, limit));
    if (strings.length !== values.length || strings.length > count || strings.some((item) => Array.from(item).length > limit))
      truncated.add(field);
  }
  for (const field of ["difficulty_min", "difficulty_max"]) {
    const number = source[field];
    if (typeof number === "number" && Number.isInteger(number) && number >= 1 && number <= 5) input[field] = number;
  }
  if (typeof source.ai_review_enabled === "boolean") input.ai_review_enabled = source.ai_review_enabled;
  if (!Object.keys(input).length) return undefined;
  if (Array.isArray(source.truncated_fields)) {
    for (const field of source.truncated_fields)
      if (typeof field === "string" && INPUT_FIELDS.has(field)) truncated.add(field);
  }
  const bytes = (value: unknown) => new TextEncoder().encode(JSON.stringify(value)).length;
  // Ограничение относится к UTF-8 JSON, а не только к числу символов.
  for (;;) {
    if (truncated.size) input.truncated_fields = [...truncated].sort();
    if (bytes(input) <= MAX_INPUT_BYTES) break;
    let selected: { field: string; index?: number; text: string; bytes: number } | undefined;
    for (const [field, value] of Object.entries(input)) {
      if (field === "truncated_fields") continue;
      const candidates = typeof value === "string" ? [{ text: value }] :
        Array.isArray(value) ? value.map((text, index) => ({ text, index })) : [];
      for (const candidate of candidates) {
        if (typeof candidate.text !== "string" || !candidate.text) continue;
        const size = bytes(candidate.text);
        if (!selected || size > selected.bytes) selected = { field, ...candidate, bytes: size };
      }
    }
    if (!selected) return undefined;
    const shortened = sliceText(selected.text, Math.floor(Array.from(selected.text).length / 2));
    if (selected.index === undefined) input[selected.field] = shortened;
    else (input[selected.field] as string[])[selected.index] = shortened;
    truncated.add(selected.field);
  }
  return input;
}

// Снимок не зависит от дальнейшего изменения формы или исходного объекта контекста.
export function feedbackSnapshot(context?: FeedbackContext): FeedbackContext {
  const snapshot: FeedbackContext = {};
  const input = feedbackInput(context?.input);
  if (input) snapshot.input = input;
  if (typeof context?.requestId === "string" && CODE.test(context.requestId)) snapshot.requestId = context.requestId;
  if (typeof context?.errorCode === "string" && CODE.test(context.errorCode)) snapshot.errorCode = context.errorCode;
  if (typeof context?.status === "number" && Number.isInteger(context.status) && context.status >= 100 && context.status <= 599)
    snapshot.status = context.status;
  const date = context?.occurredAt;
  if (typeof date === "string"
    && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?(?:Z|[+-]\d{2}:\d{2})$/.test(date)
    && Number.isFinite(Date.parse(date))) snapshot.occurredAt = new Date(date).toISOString();
  return snapshot;
}

const INPUT_LABELS: Record<string, string> = {
  products_text: "Продукты", products: "Продукты списком", description: "Пожелания к рецепту",
  preferences: "Вкусы и стиль", exclusions: "Исключить продукты", equipment: "Посуда и техника",
  request_context: "Что ещё учесть", instruction: "Что изменить в рецепте",
  difficulty_min: "Сложность — от", difficulty_max: "Сложность — до",
  ai_review_enabled: "Дополнительная ИИ-проверка",
};

// Превью строится из того же ограниченного снимка, который разрешён для отправки.
export function feedbackPreview(value: unknown): { label: string; value: string }[] {
  const input = feedbackInput(value);
  if (!input) return [];
  const rows: { label: string; value: string }[] = [];
  for (const [field, label] of Object.entries(INPUT_LABELS)) {
    if (!Object.hasOwn(input, field)) continue;
    const item = input[field];
    const text = Array.isArray(item) ? item.join("\n") :
      typeof item === "boolean" ? item ? "Включена" : "Выключена" : String(item);
    rows.push({ label, value: text || "Не указано" });
  }
  if (Array.isArray(input.truncated_fields) && input.truncated_fields.length) rows.push({
    label: "Сокращено из-за ограничения размера",
    value: input.truncated_fields.map((field) => INPUT_LABELS[String(field)]).filter(Boolean).join(", "),
  });
  return rows;
}

export function feedbackPayload(
  kind: FeedbackKind, comment: string, attachInput: boolean, context?: FeedbackContext,
): FeedbackPayload {
  if (kind !== "feedback" && kind !== "problem") throw new Error("Выберите тип обращения.");
  const text = comment.trim();
  if (!text) throw new Error("Напишите комментарий к обращению.");
  if (text.length > FEEDBACK_COMMENT_LIMIT) throw new Error("Сократите комментарий до 2000 символов.");
  const snapshot = feedbackSnapshot(context);
  const payload: FeedbackPayload = { kind, comment: text };
  if (snapshot.requestId) payload.request_id = snapshot.requestId;
  if (snapshot.errorCode) payload.error_code = snapshot.errorCode;
  if (snapshot.status !== undefined) payload.http_status = snapshot.status;
  if (snapshot.occurredAt) payload.occurred_at = snapshot.occurredAt;
  if (attachInput && snapshot.input) payload.input = snapshot.input;
  return payload;
}
