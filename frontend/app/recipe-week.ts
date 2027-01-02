import { weekForDate } from "./week-archive";
import type { AccountEntry, AccountPlan } from "./week-account";

export type RecipeTarget = { date: string; week: string; slot: number; id: number; batches: number };

export function localDay(now = new Date()): string {
  return String(now.getFullYear()).padStart(4, "0") + "-"
    + String(now.getMonth() + 1).padStart(2, "0") + "-" + String(now.getDate()).padStart(2, "0");
}

export function recipeTarget(date: string, meal: number, id: number | null, batches: number): RecipeTarget | null {
  const week = weekForDate(date);
  if (!week || week < "0001-01-01" || !Number.isSafeInteger(meal) || meal < 0 || meal > 2
    || !Number.isSafeInteger(id) || id === null || id < 1 || id > 2147483647
    || !Number.isSafeInteger(batches) || batches < 1 || batches > 10) return null;
  const day = (Date.parse(date + "T00:00:00Z") - Date.parse(week + "T00:00:00Z")) / 86400000;
  return { date, week, slot: day * 3 + meal, id, batches };
}

export function sameTarget(a: RecipeTarget | null, b: RecipeTarget | null): boolean {
  return !!a && !!b && a.week === b.week && a.slot === b.slot && a.id === b.id && a.batches === b.batches;
}

// Уже приготовленное блюдо с тем же количеством не переводим обратно в черновик.
export function containsTarget(plan: AccountPlan, target: RecipeTarget): boolean {
  return plan.week === target.week && plan.entries.some(row => row.slot === target.slot
    && row.id === target.id && row.batches === target.batches);
}

export function withRecipe(plan: AccountPlan, target: RecipeTarget): AccountEntry[] {
  if (plan.week !== target.week) throw new Error("Выбрана другая неделя.");
  return [...plan.entries.filter(row => row.slot !== target.slot).map(row => ({ ...row })),
    { slot: target.slot, id: target.id, batches: target.batches, done: false }].sort((a, b) => a.slot - b.slot);
}
