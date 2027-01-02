export class ApiError extends Error {
  constructor(message: string, public status: number, public code = "", public requestId = "") {
    super(message);
    this.name = "ApiError";
  }
}

export type SessionRejection = { token: string; reason: "expired" | "verification" };
const sessionListeners = new Set<(event: SessionRejection) => void>();

// Контекст передаётся только внутри модуля; DOM-событий, хранения и журнала нет.
export function watchSessionRejections(listener: (event: SessionRejection) => void) {
  sessionListeners.add(listener);
  return () => { sessionListeners.delete(listener); };
}

function defaultAuthorization(headers: HeadersInit | undefined): boolean {
  if (!headers) return true;
  if (Array.isArray(headers)) return !headers.some(([name]) => name.toLowerCase() === "authorization");
  if (typeof (headers as Headers).has === "function") return !(headers as Headers).has("authorization");
  return !Object.keys(headers).some(name => name.toLowerCase() === "authorization");
}

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

const REQUEST_FIELDS = new Map([
  ["products", "Продукты"], ["products_text", "Продукты"],
  ["description", "Пожелания к рецепту"], ["preferences", "Вкусы и стиль"],
  ["exclusions", "Аллергии и ограничения"], ["request_context", "Что ещё учесть?"],
  ["difficulty", "Сложность"], ["difficulty_min", "Сложность от"], ["difficulty_max", "Сложность до"],
  ["equipment", "Способ приготовления"], ["provider", "Генератор"],
  ["ai_review_enabled", "Дополнительная ИИ-проверка"],
]);
const PROFILE_FIELDS = new Map([
  ["preferences", "Вкусы и интересы"], ["exclusions", "Продукты, которые не предлагать"],
  ["allergies", "Аллергии"], ["provider", "Предпочтительный генератор"],
  ["use_preferences", "Учитывать мои вкусы"], ["learn_from_feedback", "Использовать мои оценки для рекомендаций"],
  ["save_history", "Сохранять историю генераций"], ["ai_review_enabled", "Дополнительная ИИ-проверка"],
]);
const VALIDATION_HINTS = new Map([
  ["missing", "заполните поле"], ["string_too_long", "сократите текст"],
  ["string_too_short", "добавьте текст"], ["string_type", "укажите текст"],
  ["too_long", "сократите число значений"], ["too_short", "добавьте хотя бы одно значение"],
  ["int_parsing", "укажите целое число"], ["int_type", "укажите целое число"],
  ["int_from_float", "укажите целое число"], ["float_parsing", "укажите число"],
  ["float_type", "укажите число"], ["finite_number", "укажите конечное число"],
  ["greater_than", "проверьте допустимые границы"], ["greater_than_equal", "проверьте допустимые границы"],
  ["less_than", "проверьте допустимые границы"], ["less_than_equal", "проверьте допустимые границы"],
  ["literal_error", "выберите доступный вариант"], ["enum", "выберите доступный вариант"],
  ["bool_parsing", "выберите допустимый вариант"], ["bool_type", "выберите допустимый вариант"],
]);

// Из стандартного HTTP 422 берём только закрытые имена полей и типы ошибки.
// input, msg, ctx и произвольные сегменты loc в пользовательское сообщение не попадают.
export function requestValidationMessage(detail: unknown, path: string): string | null {
  if (!Array.isArray(detail) || !detail.length) return null;
  const endpoint = path.split(/[?#]/, 1)[0];
  const profile = endpoint === "/api/profile";
  const generation = /^\/api\/(?:v1\/(?:mvp\/)?)?recipes\/generate$/.test(endpoint);
  const refinement = /^\/api\/(?:v1\/recipes\/refine|recipes\/(?:refine-transient|[1-9]\d*\/refine))$/.test(endpoint);
  if (!profile && !generation && !refinement) return null;
  const messages = new Map<string, string>();
  let omitted = detail.length > 40;
  for (const item of detail.slice(0, 40)) {
    if (!item || typeof item !== "object" || !Array.isArray(item.loc) || item.loc[0] !== "body") {
      omitted = true; continue;
    }
    let segments = item.loc.slice(1);
    let prefix = "";
    if (refinement && segments[0] === "source") {
      segments = segments.slice(1); prefix = "Исходный запрос — ";
    }
    if (segments.length < 1 || segments.length > 2 || typeof segments[0] !== "string") {
      omitted = true; continue;
    }
    const key = segments[0];
    let label = (profile ? PROFILE_FIELDS : REQUEST_FIELDS).get(key);
    if (refinement && !prefix && key === "instruction") label = "Комментарий к рецепту";
    if (refinement && !prefix && key === "scope") label = "Вид изменения рецепта";
    if (!label || (segments.length === 2 &&
        (!Number.isSafeInteger(segments[1]) || segments[1] < 0 || segments[1] >= 100 ||
         !["products", "preferences", "exclusions", "allergies", "equipment"].includes(key)))) {
      omitted = true; continue;
    }
    if (segments.length === 2) label += `, пункт ${segments[1] + 1}`;
    const title = prefix + label;
    if (!messages.has(title)) messages.set(title, `«${title}»: ${VALIDATION_HINTS.get(item.type) || "проверьте значение"}.`);
  }
  if (!messages.size) return null;
  const lines = [...messages.values()].slice(0, 3);
  if (messages.size > 3 || omitted) lines.push("Проверьте также остальные поля формы.");
  return lines.join(" ");
}

export async function api<T>(path: string, init: RequestInit = {}, token?: string): Promise<T> {
  const controller = new AbortController();
  const requestId = crypto.randomUUID();
  let correlation = requestId;
  let abortCause: "timeout" | "cancel" | undefined;
  const abort = (cause: "timeout" | "cancel") => {
    if (controller.signal.aborted) return;
    abortCause = cause;
    controller.abort();
  };
  const externalSignal = init.signal;
  const cancel = () => abort("cancel");
  externalSignal?.addEventListener("abort", cancel, { once: true });
  if (externalSignal?.aborted) cancel();
  const timeout = window.setTimeout(() => abort("timeout"), 35_000);
  try {
    const response = await fetch(`${API_URL}${path}`, {
      ...init,
      cache: "no-store",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "X-Request-ID": requestId,
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...init.headers,
      },
    });
    const serverId = response.headers?.get?.("x-request-id");
    if (typeof serverId === "string" && /^[A-Za-z0-9._-]{1,64}$/.test(serverId)) correlation = serverId;
    if (!response.ok) {
      let message = "Не удалось выполнить запрос. Попробуйте ещё раз.";
      let code = "";
      try {
        const payload = await response.json();
        const detail = payload.detail;
        if (typeof payload.message === "string") message = payload.message;
        else if (typeof detail === "string") message = detail;
        else if (detail && typeof detail.message === "string") message = detail.message;
        else if (response.status === 422) message = requestValidationMessage(detail, path) || message;
        if (typeof payload.code === "string") code = payload.code;
        else if (detail && typeof detail.code === "string") code = detail.code;
      } catch (caught) {
        if (controller.signal.aborted) throw caught;
        // Пустой ответ сохраняет общее сообщение об ошибке.
      }
      if (token && !controller.signal.aborted && defaultAuthorization(init.headers)
        && !path.split(/[?#]/, 1)[0].startsWith("/api/auth/")
        && (response.status === 401 || response.status === 403 && code === "EMAIL_NOT_VERIFIED")) {
        const event: SessionRejection = { token, reason: response.status === 401 ? "expired" : "verification" };
        for (const listener of [...sessionListeners]) {
          try { listener(event); } catch { /* Ошибка интерфейса не меняет исходный HTTP-отказ. */ }
        }
      }
      throw new ApiError(message, response.status, code, correlation);
    }
    if (response.status === 204) return undefined as T;
    try { return await response.json() as T; }
    catch (caught) {
      if (controller.signal.aborted) throw caught;
      throw new ApiError("Не удалось прочитать ответ сервиса. Попробуйте ещё раз.", response.status, "", correlation);
    }
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (controller.signal.aborted) {
      if (abortCause === "cancel") throw new ApiError("Запрос отменён.", 0, "", correlation);
      throw new ApiError("Сервис не ответил вовремя. Введённые данные сохранены; попробуйте ещё раз.", 0, "CLIENT_TIMEOUT", correlation);
    }
    throw new ApiError("Не удалось связаться с сервисом. Проверьте соединение и повторите попытку.", 0, "NETWORK_ERROR", correlation);
  } finally {
    window.clearTimeout(timeout);
    externalSignal?.removeEventListener("abort", cancel);
  }
}


// Идентификатор уже хранится в ApiError для диагностического контекста обращения.
export function generationErrorMessage(error: unknown, fallback: string): string {
  if (!(error instanceof ApiError)) return fallback;
  if (error.status === 504) return "Сервис подбора не ответил вовремя. Попробуйте ещё раз.";
  if (error.status === 429) return "Слишком много запросов. Подождите немного и попробуйте ещё раз.";
  if (error.status >= 500 && error.message === "Не удалось выполнить запрос. Попробуйте ещё раз.") return fallback;
  return error.message;
}
