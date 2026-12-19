export type SearchableFood = { id: string; name: string; search_terms?: string[]; clarification_terms?: string[] };

export function normalizeFoodSearch(value: string): string {
  return value.toLocaleLowerCase("ru").replace(/ё/g, "е").trim().replace(/\s+/g, " ");
}

export function filterFoods<T extends SearchableFood>(foods: T[], query: string, selected: string | null): T[] {
  const search = normalizeFoodSearch(query);
  const isClarification = search && foods.some((food) => food.clarification_terms?.some((term) => normalizeFoodSearch(term) === search));
  return foods.filter((food) => food.id === selected || !search
    || (isClarification ? food.clarification_terms?.some((term) => normalizeFoodSearch(term) === search)
      : normalizeFoodSearch([food.name, ...(food.search_terms ?? [])].join(" ")).includes(search)));
}

export function candidateFoods<T extends SearchableFood>(foods: T[], ids: string[]): T[] {
  const byId = new Map(foods.map((food) => [food.id, food]));
  return [...new Set(ids)].flatMap((id) => byId.has(id) ? [byId.get(id)!] : []);
}

// Поздний ответ по прежнему рецепту не меняет продукт, ошибку и индикатор нового.
export async function currentProductLookup<T>(lookup: () => Promise<T>, current: () => boolean,
  apply: (product: T) => void, failed: (error: unknown) => void, finished: () => void): Promise<void> {
  try {
    const product = await lookup();
    if (current()) apply(product);
  } catch (error) {
    if (current()) failed(error);
  } finally {
    if (current()) finished();
  }
}
