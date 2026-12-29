import type { HistoryItem } from "./recipe-library";
import { libraryAvailability } from "./recipe-library";
import type { Ingredient } from "./shopping-list";

export const meals = ["Завтрак", "Обед", "Ужин"];
export type Entry = { slot: number; id: number; batches: number; done: boolean };
const day = 86400000;
function iso(ms: number) { return new Date(ms).toISOString().slice(0, 10); }

// Дату выбирают по местному календарю. В UTC считаем только номера дней.
export function monday(date: Date) {
  const local = Date.UTC(date.getFullYear(), date.getMonth(), date.getDate());
  return iso(local - ((date.getDay() + 6) % 7) * day);
}
export function shift(date: string, days: number) {
  return iso(Date.parse(date + "T00:00:00Z") + days * day);
}
export function slotLabel(week: string, slot: number) {
  const date = shift(week, Math.floor(slot / 3)).slice(5).split("-").reverse().join(".");
  return date + " · " + meals[slot % 3];
}

export function readWeek(raw: string | null): Entry[] | null {
  if (raw === null) return [];
  if (raw.length > 5000) return null;
  try {
    const data: unknown = JSON.parse(raw);
    if (!Array.isArray(data) || data.length > 21) return null;
    const slots = new Set<number>();
    const rows: Entry[] = [];
    for (const row of data) {
      if (!row || typeof row.done !== "boolean" || !Number.isSafeInteger(row.slot)
        || row.slot < 0 || row.slot >= 21 || slots.has(row.slot)
        || !Number.isSafeInteger(row.batches) || row.batches < 1 || row.batches > 10
        || !Number.isSafeInteger(row.id) || row.id < 1) return null;
      slots.add(row.slot);
      rows.push({ slot: row.slot, id: row.id, batches: row.batches, done: row.done });
    }
    return rows;
  } catch { return null; }
}

export function place(rows: Entry[], entry: Entry, from = entry.slot) {
  if (from !== entry.slot && rows.some(row => row.slot === entry.slot)) return rows;
  return [...rows.filter(row => row.slot !== from), entry].sort((a, b) => a.slot - b.slot);
}

export function usable(recipe: HistoryItem | undefined): recipe is HistoryItem {
  return !!recipe && recipe.is_saved && libraryAvailability(recipe) === "available" && !!recipe.ingredients?.length;
}

// Складываем только одинаково названные товары в однозначных единицах.
export function groceries(rows: Entry[], recipes: Map<number, HistoryItem>) {
  const sums = new Map<string, { name: string; milli: number; unit: string }>();
  const items: Ingredient[] = [];
  let unavailable = 0;
  for (const row of rows) {
    if (row.done) continue;
    const recipe = recipes.get(row.id);
    if (!usable(recipe)) { unavailable++; continue; }
    for (const { name, quantity } of recipe.ingredients) {
      const match = /^(\d{1,5})(?:[.,](\d{1,3}))?\s*(г|кг|мл|л|шт\.?)$/i.exec(quantity?.trim() || "");
      const amount = match && Number(match[1] + (match[2] || "").padEnd(3, "0"));
      if (!amount || !match) {
        items.push({ name, quantity: row.batches === 1 ? quantity : (quantity || "по рецепту") + " × " + row.batches });
        continue;
      }
      const raw = match[3].toLowerCase().replace(".", "");
      const unit = raw === "кг" ? "г" : raw === "л" ? "мл" : raw;
      const key = JSON.stringify([name.trim().toLowerCase(), unit]);
      const sum = sums.get(key) ?? { name, milli: 0, unit };
      sum.milli += amount * row.batches * (unit === raw ? 1 : 1000);
      sums.set(key, sum);
    }
  }
  for (const { name, milli, unit } of sums.values()) {
    items.push({ name, quantity: String(milli / 1000).replace(".", ",") + " " + unit });
  }
  return { items, unavailable };
}
