export class ApiError extends Error {
  constructor(message: string, public status: number, public code = "") {
    super(message);
    this.name = "ApiError";
  }
}

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export async function api<T>(path: string, init: RequestInit = {}, token?: string): Promise<T> {
  const controller = new AbortController();
  const externalSignal = init.signal;
  const cancel = () => controller.abort();
  externalSignal?.addEventListener("abort", cancel, { once: true });
  if (externalSignal?.aborted) controller.abort();
  const timeout = window.setTimeout(() => controller.abort(), 35_000);
  try {
    const response = await fetch(`${API_URL}${path}`, {
      ...init,
      cache: "no-store",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        "X-Request-ID": crypto.randomUUID(),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...init.headers,
      },
    });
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
      } catch { /* Пустой ответ сохраняет общее сообщение об ошибке. */ }
      throw new ApiError(message, response.status, code);
    }
    if (response.status === 204) return undefined as T;
    return await response.json() as T;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    if (error instanceof Error && error.name === "AbortError") {
      throw new ApiError("Сервис не ответил вовремя. Введённые данные сохранены; попробуйте ещё раз.", 0);
    }
    throw new ApiError("Не удалось связаться с сервисом. Проверьте соединение и повторите попытку.", 0);
  } finally {
    window.clearTimeout(timeout);
    externalSignal?.removeEventListener("abort", cancel);
  }
}
