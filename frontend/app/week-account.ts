import type { Entry } from "./week-menu";
import { weekForDate } from "./week-archive";

export type AccountEntry = Omit<Entry, "id"> & { id: number | null };
export type AccountPlan = { week: string; version: number; entries: AccountEntry[] };
export type AccountWeek = { week: string; version: number; dishes: number };
export type AccountPage = { items: AccountWeek[]; next_before: string | null };
type Client = (path: string, init?: RequestInit) => Promise<unknown>;
const invalid = () => new Error("Не удалось прочитать меню аккаунта. Обновите список.");
const integer = (value: unknown, min: number, max: number): value is number =>
  Number.isSafeInteger(value) && Number(value) >= min && Number(value) <= max;
const week = (value: unknown): value is string => typeof value === "string" && weekForDate(value) === value;

export function samePlanEntries(a: AccountEntry[], b: AccountEntry[]) {
  const normalize = (rows: AccountEntry[]) => rows.map(({ slot, id, batches, done }) => ({ slot, id, batches, done }))
    .sort((left, right) => left.slot - right.slot);
  return JSON.stringify(normalize(a)) === JSON.stringify(normalize(b));
}

export function accountPlan(value: unknown, expected: string): AccountPlan {
  if (!value || typeof value !== "object") throw invalid();
  const data = value as AccountPlan;
  if (!week(data.week) || data.week !== expected || !integer(data.version, 0, 2147483647)
    || !Array.isArray(data.entries) || data.entries.length > 21) throw invalid();
  const slots = new Set<number>();
  const entries = data.entries.map(row => {
    if (!row || !integer(row.slot, 0, 20) || slots.has(row.slot) || !integer(row.batches, 1, 10)
      || typeof row.done !== "boolean" || (row.id !== null && !integer(row.id, 1, 2147483647))) throw invalid();
    slots.add(row.slot);
    return { slot: row.slot, id: row.id, batches: row.batches, done: row.done };
  });
  if (!data.version && entries.length) throw invalid();
  return { week: data.week, version: data.version, entries };
}

export function accountPage(value: unknown, before: string | null = null): AccountPage {
  if (!value || typeof value !== "object") throw invalid();
  const data = value as AccountPage;
  if (!Array.isArray(data.items) || data.items.length > 20) throw invalid();
  let previous = before;
  const items = data.items.map(row => {
    if (!row || !week(row.week) || !integer(row.version, 1, 2147483647)
      || !integer(row.dishes, 1, 21) || (previous !== null && row.week >= previous)) throw invalid();
    previous = row.week;
    return { week: row.week, version: row.version, dishes: row.dishes };
  });
  if (data.next_before !== null && (!items.length || data.next_before !== previous)) throw invalid();
  return { items, next_before: data.next_before };
}

export async function readAccountPlan(client: Client, value: string, signal?: AbortSignal) {
  if (!week(value)) throw invalid();
  return accountPlan(await client("/api/week-plans/" + value, { signal }), value);
}

export async function writeAccountPlan(client: Client, value: string, version: number, rows: AccountEntry[], signal?: AbortSignal) {
  if (!week(value) || !integer(version, 0, 2147483646)) throw invalid();
  const entries = accountPlan({ week: value, version: version || 1, entries: rows }, value).entries;
  const result = accountPlan(await client("/api/week-plans/" + value,
    { method: "PUT", signal, body: JSON.stringify({ expected_version: version, entries }) }), value);
  if (result.version !== version + 1 || !samePlanEntries(result.entries, entries)) throw invalid();
  return result;
}

export function restoredEntries(plan: AccountPlan): Entry[] {
  return plan.entries.filter((row): row is Entry => row.id !== null).map(row => ({ ...row }));
}

export async function accountWeeks(client: Client, before: string | null = null, signal?: AbortSignal) {
  if (before !== null && !week(before)) throw invalid();
  return accountPage(await client("/api/week-plans?limit=20" + (before ? "&before=" + before : ""), { signal }), before);
}
