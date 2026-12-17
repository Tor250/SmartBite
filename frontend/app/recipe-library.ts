export type Recipe = {
  id?: number;
  mode: "from_products" | "preferences";
  title: string;
  ingredients: { name: string; quantity: string | null }[];
  preparation_time_minutes: number | null;
  steps: { instruction: string; duration_minutes: number | null }[];
  missing_products: string[];
  warning: string;
  generator: "demo" | "ai";
  is_saved?: boolean;
  difficulty?: number | null;
  equipment?: string[];
  suitable?: boolean | null;
  liked?: boolean | null;
  review?: string | null;
  input_products?: string[];
  description?: string | null;
  request_context?: string | null;
};

export type HistoryItem = Recipe & { id: number; is_saved: boolean };
export type LibraryFilter = "saved" | "all";

export function filterRecipes(items: HistoryItem[], filter: LibraryFilter, query: string): HistoryItem[] {
  const search = query.trim().toLocaleLowerCase("ru");
  return items.filter((item) => (filter === "all" || item.is_saved) && (!search ||
    [item.title, ...item.ingredients.map((ingredient) => ingredient.name)]
      .some((value) => value.toLocaleLowerCase("ru").includes(search))));
}

export function updateHistory(items: HistoryItem[], updated: HistoryItem): HistoryItem[] {
  return items.some((item) => item.id === updated.id)
    ? items.map((item) => item.id === updated.id ? updated : item)
    : [updated, ...items];
}
