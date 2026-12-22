export const FILTER_KEYS = [
  "difficulty_min", "difficulty_max", "difficulty_state",
  "kcal_min", "kcal_max", "kcal_state", "time_min", "time_max",
  "mode", "created_from", "created_to", "timezone", "taste", "sort",
  "protein_min", "protein_max", "fat_min", "fat_max", "carbs_min", "carbs_max",
] as const;
export type LibraryFilters = Record<typeof FILTER_KEYS[number], string>;
export const DEFAULT_LIBRARY_TIMEZONE = "Europe/Moscow";

export function libraryTimezone(value?: string): string {
  try {
    const zone = value || Intl.DateTimeFormat().resolvedOptions().timeZone;
    if (!zone) return DEFAULT_LIBRARY_TIMEZONE;
    new Intl.DateTimeFormat("ru-RU", { timeZone: zone });
    return zone;
  } catch { return DEFAULT_LIBRARY_TIMEZONE; }
}

export function readLibraryFilters(params: Pick<URLSearchParams, "get">, timezone = DEFAULT_LIBRARY_TIMEZONE): LibraryFilters {
  const values = Object.fromEntries(FILTER_KEYS.map((key) => [key, params.get(key) || ""])) as LibraryFilters;
  if (values.created_from || values.created_to) values.timezone ||= timezone;
  return values;
}

export function libraryParams(query: string, page: number, filters: LibraryFilters): URLSearchParams {
  const values = new URLSearchParams();
  if (query.trim()) values.set("q", query.trim());
  if (page > 1) values.set("page", String(page));
  for (const key of FILTER_KEYS) {
    if (key === "timezone" && !filters.created_from && !filters.created_to) continue;
    if (key === "sort" && (!filters.sort || filters.sort === "newest")) continue;
    const value = filters[key].trim();
    if (value && value !== "any") values.set(key, value);
  }
  if ((filters.created_from || filters.created_to) && !values.has("timezone")) values.set("timezone", DEFAULT_LIBRARY_TIMEZONE);
  return values;
}

export function libraryUrl(path: "/favorites" | "/history", query: string, page: number, filters: LibraryFilters): string {
  const values = libraryParams(query, page, filters);
  return path + (values.size ? `?${values}` : "");
}

export function hasLibraryFilters(filters: LibraryFilters): boolean {
  const values = libraryParams("", 1, filters);
  values.delete("sort");
  return values.size > 0;
}

export function validateLibraryFilters(filters: LibraryFilters): string {
  if (!["", "newest", "oldest", "time_asc", "difficulty_asc", "kcal_asc", "protein_desc"].includes(filters.sort || "")) return "Выберите порядок рецептов из списка.";
  if (!["", "any", "high", "medium", "low", "unrated"].includes(filters.taste)) return "Выберите оценку вкуса из списка.";
  if (!["", "any", "from_products", "preferences"].includes(filters.mode)) return "Выберите режим из списка.";
  for (const value of [filters.created_from.trim(), filters.created_to.trim()]) {
    if (!value) continue;
    const parsed = new Date(value + "T00:00:00Z");
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000-") || !Number.isFinite(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== value) {
      return "Укажите существующую дату в формате ГГГГ-ММ-ДД.";
    }
  }
  if (filters.created_from && filters.created_to && filters.created_from > filters.created_to) return "Начало периода не должно быть позже конца.";
  if ((filters.created_from || filters.created_to) && typeof Intl !== "undefined") {
    try { new Intl.DateTimeFormat("ru-RU", { timeZone: filters.timezone || DEFAULT_LIBRARY_TIMEZONE }); }
    catch { return "Проверьте часовой пояс периода."; }
  }
  for (const [prefix, limit, minimum, integer] of [
    ["difficulty", 5, 1, true], ["kcal", 4000000, 0, false], ["time", 1440, 1, true],
  ] as const) {
    const low = filters[`${prefix}_min`].trim(), high = filters[`${prefix}_max`].trim();
    for (const value of [low, high]) {
      if (value && (!Number.isFinite(Number(value)) || Number(value) < minimum || Number(value) > limit || (integer && !Number.isInteger(Number(value))))) {
        return "Проверьте границы диапазонов: сложность 1–5, время 1–1440 минут, калории от 0.";
      }
    }
    if (low && high && Number(low) > Number(high)) return "Начало диапазона не должно быть больше конца.";
    if (prefix !== "time" && filters[`${prefix}_state`] === "unknown" && (low || high)) return "Для рецептов без оценки или расчёта уберите соответствующий диапазон.";
  }
  for (const prefix of ["protein", "fat", "carbs"] as const) {
    const low = filters[`${prefix}_min`].trim(), high = filters[`${prefix}_max`].trim();
    for (const value of [low, high]) {
      if (value && (!Number.isFinite(Number(value)) || Number(value) < 0 || Number(value) > 400000)) {
        return "Границы БЖУ должны быть числами от 0 до 400000 граммов на порцию.";
      }
    }
    if (low && high && Number(low) > Number(high)) return "Начало диапазона БЖУ не должно быть больше конца.";
    if (filters.kcal_state === "unknown" && (low || high)) return "Для рецептов без полного расчёта уберите диапазоны БЖУ.";
  }
  return "";
}

export function libraryReturn(value: string | null): string | null {
  if (!value || !/^\/(history|favorites)(\?|$)/.test(value)) return null;
  const parsed = new URL(value, "https://smartbite.invalid");
  if (parsed.hash) return null;
  const page = Number(parsed.searchParams.get("page") || 1);
  return libraryUrl(parsed.pathname as "/history" | "/favorites", parsed.searchParams.get("q") || "",
    Number.isSafeInteger(page) && page > 0 ? page : 1, readLibraryFilters(parsed.searchParams));
}
