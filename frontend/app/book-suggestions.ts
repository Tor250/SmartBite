import type { HistoryItem } from "./recipe-library";

export const BOOK_REASON_LABELS = {
  liked: "Вы отметили, что понравилось",
  high_taste: "Высокая оценка вкуса",
  similar_to_liked: "Общие ингредиенты с понравившимся блюдом",
  variety: "Другой состав для разнообразия",
  preference_match: "Совпадает с вашими вкусами",
  not_recent: "Не повторяет последние подборы",
  saved: "Из вашей книги",
} as const;

export type BookReason = keyof typeof BOOK_REASON_LABELS;
export type BookSuggestion = { recipe: HistoryItem; reasons: BookReason[] };
export type BookSuggestionsResponse = {
  items: BookSuggestion[];
  personalization_enabled: boolean;
  considered: number;
  candidate_limit: number;
};

export type BookSuggestionsState =
  | { token: string; revision: number; status: "loading" }
  | { token: string; revision: number; status: "error"; message: string }
  | { token: string; revision: number; status: "ready"; data: BookSuggestionsResponse };

export function bookReasonLabels(codes: readonly unknown[]): string[] {
  const labels = new Set<string>();
  for (const code of Array.isArray(codes) ? codes : []) {
    if (typeof code === "string" && Object.prototype.hasOwnProperty.call(BOOK_REASON_LABELS, code)) {
      labels.add(BOOK_REASON_LABELS[code as BookReason]);
    }
  }
  return labels.size ? [...labels] : [BOOK_REASON_LABELS.saved];
}

// Новый аккаунт и ручное обновление сразу скрывают результат прежнего запроса.
export function visibleBookSuggestions(
  state: BookSuggestionsState | null, token: string, revision: number,
): BookSuggestionsState {
  return state?.token === token && state.revision === revision
    ? state : { token, revision, status: "loading" };
}

export async function receiveBookSuggestions(
  request: () => Promise<BookSuggestionsResponse>,
  signal: AbortSignal,
  onReady: (data: BookSuggestionsResponse) => void,
  onError: (message: string) => void,
): Promise<void> {
  if (signal.aborted) return;
  try {
    const data = await request();
    if (!signal.aborted) onReady(data);
  } catch {
    if (!signal.aborted) {
      onError("Не удалось загрузить подбор из книги. Попробуйте ещё раз; обычная книга остаётся доступной.");
    }
  }
}
