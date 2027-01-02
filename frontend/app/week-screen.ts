import type { AccountEntry, AccountPage, AccountPlan } from "./week-account";
import { samePlanEntries } from "./week-account";
import { libraryAvailability, type HistoryItem } from "./recipe-library";

export type WeekChange = { kind: "done"; slot: number; value: boolean }
  | { kind: "batches"; slot: number; value: number } | { kind: "remove"; slot: number } | { kind: "clear" };
export class WeekChanged extends Error {}

function equalEntry(a: AccountEntry | undefined, b: AccountEntry | undefined) {
  return !!a && !!b && a.slot === b.slot && a.id === b.id && a.batches === b.batches && a.done === b.done;
}

// Изменение одной записи сохраняет свежие правки остальных дней.
export function changeWeek(fresh: AccountPlan, shown: AccountPlan, change: WeekChange): AccountEntry[] {
  if (!["done", "batches", "remove", "clear"].includes(change.kind)) throw new Error("Неизвестная правка меню.");
  if (fresh.week !== shown.week) throw new WeekChanged();
  if (change.kind === "clear") {
    if (!fresh.entries.length) return [];
    if (fresh.version !== shown.version || !samePlanEntries(fresh.entries, shown.entries)) throw new WeekChanged();
    return [];
  }
  if (!Number.isSafeInteger(change.slot) || change.slot < 0 || change.slot > 20
    || (change.kind === "done" && typeof change.value !== "boolean")
    || (change.kind === "batches" && (!Number.isSafeInteger(change.value) || change.value < 1 || change.value > 10))) {
    throw new Error("Проверьте выбранное место и количество.");
  }
  const before = shown.entries.find(row => row.slot === change.slot);
  const now = fresh.entries.find(row => row.slot === change.slot);
  if (!before) throw new WeekChanged();
  if (change.kind === "remove" && !now) return fresh.entries.map(row => ({ ...row }));
  const expected = change.kind === "remove" ? null : { ...before, [change.kind]: change.value };
  if (!equalEntry(before, now) && !(expected && equalEntry(expected, now))) throw new WeekChanged();
  if (change.kind !== "remove" && before.id === null) throw new Error("Удалённую ссылку можно только убрать из меню.");
  return fresh.entries.filter(row => row.slot !== change.slot)
    .map(row => ({ ...row })).concat(expected ? [expected] : []).sort((a, b) => a.slot - b.slot);
}

export function weekListAfter(page: AccountPage, plan: AccountPlan): AccountPage {
  const listed = page.items.some(item => item.week === plan.week);
  const inRange = !page.next_before || !page.items.length || plan.week >= page.items[page.items.length - 1].week;
  const items = page.items.filter(item => item.week !== plan.week);
  if (plan.entries.length && (listed || inRange)) items.push({ week: plan.week, version: plan.version, dishes: plan.entries.length });
  items.sort((a, b) => b.week.localeCompare(a.week));
  return { items, next_before: page.next_before };
}

export function appendWeeks(previous: AccountPage, next: AccountPage): AccountPage {
  const items = [...previous.items, ...next.items];
  if (items.length > 1040 || new Set(items.map(item => item.week)).size !== items.length) {
    throw new Error("Список недель изменился. Обновите меню.");
  }
  return { items, next_before: next.next_before };
}

export function calendarLabel(week: string, day: number): string {
  const date = new Date(Date.parse(week + "T00:00:00Z") + day * 86400000);
  return String(date.getUTCDate()).padStart(2, "0") + "."
    + String(date.getUTCMonth() + 1).padStart(2, "0") + "." + date.getUTCFullYear();
}

export async function planRecipes(client: (path: string, signal: AbortSignal) => Promise<unknown>,
  entries: AccountEntry[], signal: AbortSignal): Promise<Map<number, HistoryItem | null>> {
  if (entries.length > 21) throw new Error("Слишком много записей меню.");
  const ids = [...new Set(entries.flatMap(row => row.id === null ? [] : [row.id]))];
  const result = new Map<number, HistoryItem | null>();
  let index = 0;
  async function worker() {
    while (index < ids.length) {
      if (signal.aborted) throw new Error("Чтение отменено.");
      const id = ids[index++];
      try {
        const value = await client("/api/recipes/" + id, signal);
        if (signal.aborted) throw new Error("Чтение отменено.");
        const item = value as HistoryItem;
        result.set(id, item && item.id === id && typeof item.title === "string" && !!item.title.trim()
          && item.title.length <= 1000 && typeof item.is_saved === "boolean" && Array.isArray(item.ingredients)
          && item.ingredients.length > 0 && libraryAvailability(item) === "available" ? item : null);
      } catch {
        if (signal.aborted) throw new Error("Чтение отменено.");
        result.set(id, null);
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(3, ids.length) }, worker));
  if (signal.aborted) throw new Error("Чтение отменено.");
  return result;
}
