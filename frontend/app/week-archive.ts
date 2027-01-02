import { readWeek } from "./week-menu";

export type SavedWeek = { week: string; dishes: number };
export type WeekArchive = { weeks: SavedWeek[]; invalid: number; truncated: boolean };
const MAX_KEYS = 2000;
const MAX_WEEKS = 104;

// Ввод — местный календарный день. Для номера недели не используем часовой пояс.
export function weekForDate(value: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const ms = Date.parse(value + "T00:00:00Z");
  if (!Number.isFinite(ms) || new Date(ms).toISOString().slice(0, 10) !== value) return null;
  const monday = new Date(ms - ((new Date(ms).getUTCDay() + 6) % 7) * 86400000).toISOString().slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(monday) ? monday : null;
}

// Читаем только ключи текущего владельца. Содержимое других разделов хранилища
// и чужих аккаунтов не открывается; повреждённые планы остаются на устройстве.
export function savedWeeks(storage: Pick<Storage, "length" | "key" | "getItem">, prefix: string): WeekArchive {
  if (!/^smartbite-week-v1:[a-f0-9]{64}:$/.test(prefix)) throw new Error("Неизвестный владелец меню.");
  const length = storage.length;
  if (!Number.isSafeInteger(length) || length < 0) throw new Error("Хранилище меню недоступно.");
  const weeks: SavedWeek[] = [];
  const seen = new Set<string>();
  let invalid = 0;
  for (let index = 0; index < Math.min(length, MAX_KEYS); index++) {
    const key = storage.key(index);
    if (!key || !key.startsWith(prefix) || seen.has(key)) continue;
    seen.add(key);
    const week = key.slice(prefix.length);
    if (weekForDate(week) !== week) continue;
    const rows = readWeek(storage.getItem(key));
    if (!rows) { invalid++; continue; }
    if (rows.length) weeks.push({ week, dishes: rows.length });
  }
  weeks.sort((a, b) => b.week.localeCompare(a.week));
  return { weeks: weeks.slice(0, MAX_WEEKS), invalid,
    truncated: length > MAX_KEYS || weeks.length > MAX_WEEKS };
}
