export type PreviewItem = { name: string; also_excludes: string[] };
export type ExclusionPreviewData = { schema_version: 1; status: "empty" | "resolved" | "incomplete";
  items: PreviewItem[]; unknown: string[]; total_excluded: number };

const invalid = () => new Error("Не удалось прочитать разбор исключений.");
function name(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0 && value.length <= 100;
}

export function readExclusionPreview(value: unknown): ExclusionPreviewData {
  if (!value || typeof value !== "object") throw invalid();
  const data = value as ExclusionPreviewData;
  if (data.schema_version !== 1 || !["empty", "resolved", "incomplete"].includes(data.status)
    || !Array.isArray(data.items) || data.items.length > 512 || !Array.isArray(data.unknown)
    || data.unknown.length > 5000 || !Number.isSafeInteger(data.total_excluded)) throw invalid();
  const names = new Set<string>(), covered = new Set<string>();
  let edges = 0;
  const items = data.items.map(item => {
    if (!item || !name(item.name) || names.has(item.name) || !Array.isArray(item.also_excludes)
      || item.also_excludes.length > 200 || item.also_excludes.some(value => !name(value) || value === item.name)
      || new Set(item.also_excludes).size !== item.also_excludes.length) throw invalid();
    names.add(item.name); covered.add(item.name);
    for (const value of item.also_excludes) covered.add(value);
    edges += item.also_excludes.length;
    return { name: item.name, also_excludes: [...item.also_excludes] };
  });
  if (edges > 4096 || covered.size !== data.total_excluded || covered.size > 512
    || data.unknown.some(value => typeof value !== "string" || !value.trim() || Array.from(value).length > 1000)
    || new Set(data.unknown).size !== data.unknown.length) throw invalid();
  const status = data.unknown.length ? "incomplete" : items.length ? "resolved" : "empty";
  if (data.status !== status) throw invalid();
  return { schema_version: 1, status, items, unknown: [...data.unknown], total_excluded: covered.size };
}
