export class ApiError extends Error {
  constructor(message: string, public status: number, public code = "", public requestId = "") {
    super(message);
    this.name = "ApiError";
  }
}

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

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
        if (typeof payload.code === "string") code = payload.code;
        else if (detail && typeof detail.code === "string") code = detail.code;
      } catch (caught) {
        if (controller.signal.aborted) throw caught;
        // Пустой ответ сохраняет общее сообщение об ошибке.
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


// Код обращения связывает жалобу с закрытым журналом, не даёт доступ к данным.
export function generationErrorMessage(error: unknown, fallback: string): string {
  const message = error instanceof Error ? error.message : fallback;
  return error instanceof ApiError && /^[A-Za-z0-9._-]{1,64}$/.test(error.requestId)
    ? message + " Код обращения: " + error.requestId + "."
    : message;
}
