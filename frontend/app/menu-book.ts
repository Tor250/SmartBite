import type { HistoryItem } from "./recipe-library";
import { usable } from "./week-menu";

export const MENU_BOOK_PAGE_SIZE = 50;
export const MENU_BOOK_LIMIT = 500;
export type MenuBook = { items: HistoryItem[]; total: number; scanned: number; complete: boolean };
type FetchPage = (path: string, signal: AbortSignal) => Promise<unknown>;

function checkCancelled(signal: AbortSignal) {
  if (!signal.aborted) return;
  const error = new Error("Загрузка книги отменена.");
  error.name = "AbortError";
  throw error;
}

function invalidBook(): never {
  throw new Error("Книга изменилась или пришёл неполный ответ. Обновите список для меню.");
}

// Запрашиваем собственное избранное без фильтров основной страницы. При ошибке
// не выдаём уже загруженную часть за полную книгу. Дальнейшие запросы отменяем.
export async function loadMenuBook(fetchPage: FetchPage, signal: AbortSignal, query = "",
  onProgress: (scanned: number, total: number) => void = () => {}): Promise<MenuBook> {
  const search = query.trim();
  if (search.length > 100) throw new Error("Сократите поиск до 100 символов.");
  const items: HistoryItem[] = [];
  const ids = new Set<number>();
  let total = -1;
  let scanned = 0;
  for (let page = 1; scanned < MENU_BOOK_LIMIT; page++) {
    checkCancelled(signal);
    const params = new URLSearchParams({ kind: "saved", sort: "oldest",
      page: String(page), page_size: String(MENU_BOOK_PAGE_SIZE) });
    if (search) params.set("q", search);
    const raw = await fetchPage("/api/recipes/page?" + params, signal);
    checkCancelled(signal);
    if (!raw || typeof raw !== "object") invalidBook();
    const result = raw as { items: HistoryItem[]; total: number; page: number; pages: number; page_size: number };
    if (!Number.isSafeInteger(result.total) || result.total < 0 || !Array.isArray(result.items)
      || result.page !== page || result.page_size !== MENU_BOOK_PAGE_SIZE
      || result.pages !== Math.max(1, Math.ceil(result.total / MENU_BOOK_PAGE_SIZE))
      || result.items.length !== Math.max(0, Math.min(MENU_BOOK_PAGE_SIZE,
        result.total - (page - 1) * MENU_BOOK_PAGE_SIZE))) invalidBook();
    if (total < 0) total = result.total;
    if (result.total !== total) invalidBook();
    for (const recipe of result.items) {
      if (!recipe || !Number.isSafeInteger(recipe.id) || recipe.id < 1 || ids.has(recipe.id)) invalidBook();
      ids.add(recipe.id);
      scanned++;
      if (!usable(recipe)) continue;
      if (typeof recipe.title !== "string" || !recipe.title.trim() || recipe.title.length > 200
        || !Array.isArray(recipe.ingredients) || recipe.ingredients.length > 40
        || recipe.ingredients.some(item => !item || typeof item.name !== "string"
          || !item.name.trim() || item.name.length > 100
          || (item.quantity !== null && typeof item.quantity !== "string"))) invalidBook();
      items.push(recipe);
    }
    onProgress(scanned, total);
    if (scanned >= total) break;
  }
  return { items, total, scanned, complete: scanned >= total };
}
