export type ManualLabelValues = { name: string; kcal: number; protein: number; fat: number; carbs: number };
export type SavedLabel = ManualLabelValues & { key: string; recipe_created_at: string };
export type SavedLabels = { items: SavedLabel[]; recipe_limit: number; item_limit: number; limited: boolean; has_sources: boolean; nutrient_basis: "100g" };
export type LabelViewState = { status: "loading" } | { status: "ready"; data: SavedLabels }
  | { status: "error"; authRequired: boolean };
export type StoredLabelState = LabelViewState & { owner: string; context: string; query: string; revision: number };

function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}
function keys(value: Record<string, unknown>, expected: string[]) {
  const actual = Object.keys(value);
  return actual.length === expected.length && actual.every((key) => expected.includes(key));
}
function integer(value: unknown, min: number, max: number): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min && value <= max;
}
function fact(value: unknown, maximum: number): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= maximum;
}
function timestamp(value: unknown): value is string {
  if (typeof value !== "string" || !/^(?!0000)\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$/.test(value)) return false;
  const parsed = Date.parse(value.replace(/(\.\d{3})\d+(?=Z|\+00:00$)/, "$1"));
  return Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 19) === value.slice(0, 19);
}
function invalid(): never { throw new Error("Некорректный список сохранённых этикеток."); }

export function decodeSavedLabels(value: unknown): SavedLabels {
  if (!record(value) || !keys(value, ["items", "recipe_limit", "item_limit", "limited", "has_sources", "nutrient_basis"])
    || !integer(value.recipe_limit, 1, 200) || !integer(value.item_limit, 1, 20)
    || typeof value.limited !== "boolean" || typeof value.has_sources !== "boolean" || value.nutrient_basis !== "100g"
    || !Array.isArray(value.items) || value.items.length > value.item_limit
    || !value.has_sources && (value.limited || value.items.length > 0)) invalid();
  const seen = new Set<string>();
  const items = value.items.map((row: unknown): SavedLabel => {
    if (!record(row) || !keys(row, ["key", "name", "kcal", "protein", "fat", "carbs", "recipe_created_at"])
      || typeof row.key !== "string" || !/^[1-9]\d{0,18}:(?:[0-9]|[1-3][0-9])$/.test(row.key) || seen.has(row.key)
      || typeof row.name !== "string" || row.name.length > 400 || [...row.name].length > 200 || !row.name.trim()
      || !fact(row.kcal, 1000) || !fact(row.protein, 100) || !fact(row.fat, 100) || !fact(row.carbs, 100)
      || !timestamp(row.recipe_created_at)) invalid();
    seen.add(row.key);
    return { key: row.key, name: row.name, kcal: row.kcal, protein: row.protein, fat: row.fat, carbs: row.carbs,
      recipe_created_at: row.recipe_created_at };
  });
  return { items, recipe_limit: value.recipe_limit, item_limit: value.item_limit, limited: value.limited, has_sources: value.has_sources, nutrient_basis: "100g" };
}

export function visibleLabels(state: StoredLabelState | null, owner: string, context: string, query: string, revision: number): LabelViewState {
  if (!owner || !state || state.owner !== owner || state.context !== context || state.query !== query || state.revision !== revision) return { status: "loading" };
  if (state.status === "ready") return { status: "ready", data: state.data };
  if (state.status === "error") return { status: "error", authRequired: state.authRequired };
  return { status: "loading" };
}

const normalized = (value: string) => value.normalize("NFKC").toLocaleLowerCase("ru").replace(/ё/g, "е").trim().replace(/\s+/g, " ");
export function filterSavedLabels(items: SavedLabel[], search: string): SavedLabel[] {
  const query = normalized(search);
  return items.filter((item) => normalized(item.name).includes(query));
}

// Строка сохраняет короткие дроби без превращения малой величины в ноль.
export const labelFactText = (value: number) => String(value).replace(".", ",");
