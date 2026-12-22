/** Описание серверного словаря; поиск не меняет исключения или профиль. */
export type ExclusionEntry = { name: string; aliases: string[]; also_excludes: string[] };
export type ExclusionReference = { schema_version: 1; total: number; items: ExclusionEntry[] };

const text = (value: unknown): value is string => typeof value === "string"
  && value.length >= 1 && value.length <= 100 && value.trim() === value;
const record = (value: unknown): value is Record<string, unknown> => !!value
  && typeof value === "object" && !Array.isArray(value);
const names = (value: unknown, min: number, max: number): value is string[] => Array.isArray(value)
  && value.length >= min && value.length <= max && value.every(text) && new Set(value).size === value.length;

export function readExclusionReference(value: unknown): ExclusionReference {
  if (!record(value) || value.schema_version !== 1 || typeof value.total !== "number" || !Number.isInteger(value.total)
      || !Array.isArray(value.items) || value.items.length < 1 || value.items.length > 200
      || value.total !== value.items.length) throw new Error("Некорректный справочник исключений.");
  const items = value.items.map((row): ExclusionEntry => {
    if (!record(row) || !text(row.name) || !names(row.aliases, 1, 100)
        || !row.aliases.includes(row.name) || !names(row.also_excludes, 0, 200)
        || row.also_excludes.includes(row.name)) throw new Error("Некорректная запись справочника.");
    return { name: row.name, aliases: [...row.aliases], also_excludes: [...row.also_excludes] };
  });
  const keys = new Set(items.map((item) => item.name));
  if (keys.size !== items.length || items.some((item) => item.also_excludes.some((name) => !keys.has(name)))) {
    throw new Error("Несогласованные группы справочника.");
  }
  return { schema_version: 1, total: items.length, items };
}

const normalized = (value: string) => value.normalize("NFKC").toLowerCase().replace(/ё/g, "е")
  .replace(/\s+/g, " ").trim();

export function findExclusions(items: readonly ExclusionEntry[], query: string): ExclusionEntry[] {
  const needle = normalized(query);
  return items.filter((item) => !needle || [item.name, ...item.aliases, ...item.also_excludes]
    .some((value) => normalized(value).includes(needle)));
}
