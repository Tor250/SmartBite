export const FILTER_KEYS = [
  "difficulty_min", "difficulty_max", "difficulty_state",
  "kcal_min", "kcal_max", "kcal_state", "time_min", "time_max",
  "mode", "created_from", "created_to", "timezone", "taste", "sort",
  "protein_min", "protein_max", "fat_min", "fat_max", "carbs_min", "carbs_max",
] as const;
export type LibraryFilters = Record<typeof FILTER_KEYS[number], string>;
export const DEFAULT_LIBRARY_TIMEZONE = "Europe/Moscow";

export const LIBRARY_FILTER_GROUPS = {
  difficulty: { label: "Сложность", keys: ["difficulty_min", "difficulty_max", "difficulty_state"] },
  kcal: { label: "Калории на порцию", keys: ["kcal_min", "kcal_max", "kcal_state"] },
  time: { label: "Время приготовления", keys: ["time_min", "time_max"] },
  taste: { label: "Оценка вкуса", keys: ["taste"] },
  mode: { label: "Режим подбора", keys: ["mode"] },
  date: { label: "Дата создания", keys: ["created_from", "created_to", "timezone"] },
  protein: { label: "Белки на порцию", keys: ["protein_min", "protein_max"] },
  fat: { label: "Жиры на порцию", keys: ["fat_min", "fat_max"] },
  carbs: { label: "Углеводы на порцию", keys: ["carbs_min", "carbs_max"] },
} as const satisfies Record<string, { label: string; keys: readonly (keyof LibraryFilters)[] }>;

export type LibraryFilterGroup = keyof typeof LIBRARY_FILTER_GROUPS;
export const LIBRARY_FILTER_TYPES = Object.keys(LIBRARY_FILTER_GROUPS) as LibraryFilterGroup[];

export function libraryFilterGroups(filters: LibraryFilters): LibraryFilterGroup[] {
  const values = libraryParams("", 1, filters);
  return LIBRARY_FILTER_TYPES.filter((group) => LIBRARY_FILTER_GROUPS[group].keys.some((key) => values.has(key)));
}

export function withoutLibraryFilter(filters: LibraryFilters, group: LibraryFilterGroup): LibraryFilters {
  const next = { ...filters };
  for (const key of LIBRARY_FILTER_GROUPS[group].keys) next[key] = "";
  return next;
}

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
  if (value === "/recommendations") return value;
  if (value === "/menu") return value;
  if (value?.startsWith("/menu?")) {
    if (value.length > 100) return null;
    const parsed = new URL(value, "https://smartbite.invalid");
    const day = parsed.searchParams.get("date");
    return !parsed.hash && parsed.pathname === "/menu" && parsed.searchParams.size === 1 && menuDay(day)
      ? menuUrl(day) : null;
  }
  if (!value || !/^\/(history|favorites)(\?|$)/.test(value)) return null;
  const parsed = new URL(value, "https://smartbite.invalid");
  if (parsed.hash) return null;
  const page = Number(parsed.searchParams.get("page") || 1);
  return libraryUrl(parsed.pathname as "/history" | "/favorites", parsed.searchParams.get("q") || "",
    Number.isSafeInteger(page) && page > 0 ? page : 1, readLibraryFilters(parsed.searchParams));
}

export function menuDay(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value < "0001-01-01") return false;
  const ms = Date.parse(value + "T00:00:00Z");
  return Number.isFinite(ms) && new Date(ms).toISOString().slice(0, 10) === value;
}

export function menuUrl(day: string): string {
  if (!menuDay(day)) throw new Error("Укажите существующий календарный день.");
  return "/menu?date=" + day;
}
