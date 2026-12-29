export type Recipe = {
  purchase_kopecks?: number | null;
  availability?: "available" | "blocked" | "check_unavailable";
  created_at?: string | null;
  presentation_receipt?: string | null;
  id?: number | null;
  provider?: "default" | "gemini" | "qwen";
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
  difficulty_min?: number | null;
  difficulty_max?: number | null;
  estimated_difficulty?: number | null;
  personal_difficulty?: number | null;
  effective_difficulty?: number | null;
  kcal_per_serving?: number | null;
  protein_per_serving?: number | null;
  fat_per_serving?: number | null;
  carbs_per_serving?: number | null;
  nutrition_servings?: number | null;
  equipment?: string[];
  suitable?: boolean | null;
  liked?: boolean | null;
  review?: string | null;
  taste_score?: number | null;
  clarity_score?: number | null;
  review_status?: "not_requested" | "passed";
  input_products?: string[];
  description?: string | null;
  request_context?: string | null;
  request_preferences?: string[];
  request_exclusions?: string[];
};

export type RecipeRequest = {
  mode: Recipe["mode"];
  products: string[];
  products_text?: string | null;
  description: string | null;
  preferences: string[];
  exclusions: string[];
  difficulty: number | null;
  difficulty_min?: number | null;
  difficulty_max?: number | null;
  equipment: string[];
  request_context: string | null;
  ai_review_enabled?: boolean;
  provider?: "default" | "gemini" | "qwen";
};

export function requestFromRecipe(recipe: Recipe): RecipeRequest {
  return {
    provider: recipe.provider ?? "default",
    mode: recipe.mode, products: recipe.input_products ?? [], description: recipe.description ?? null,
    preferences: recipe.request_preferences ?? [], exclusions: recipe.request_exclusions ?? [],
    difficulty: recipe.difficulty ?? null,
    difficulty_min: recipe.difficulty_min ?? null, difficulty_max: recipe.difficulty_max ?? null, equipment: recipe.equipment ?? [],
    request_context: recipe.request_context ?? null,
  };
}

export type HistoryItem = Recipe & { id: number; is_saved: boolean };
export type LibraryFilter = "saved" | "all";

export function libraryAvailability(recipe: Recipe): "available" | "blocked" | "check_unavailable" {
  if (recipe.availability === undefined || recipe.availability === "available") return "available";
  return recipe.availability === "blocked" ? "blocked" : "check_unavailable";
}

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

export function effectiveDifficulty(recipe: Recipe): number | null {
  const value = recipe.personal_difficulty ?? recipe.estimated_difficulty;
  return value != null && Number.isInteger(value) && value >= 1 && value <= 5 ? value : null;
}


// GET и изменение метаданных того же рецепта не теряют ещё не подтверждённый показ.
export function retainPresentation(current: Recipe, previous: Recipe | null): Recipe {
  if (current.presentation_receipt || !current.id || current.id !== previous?.id || !previous?.presentation_receipt) return current;
  return { ...current, presentation_receipt: previous.presentation_receipt };
}

// После разбора в ответе дальнейшие действия используют явный список, без повторного исходного текста.
export function requestAfterGeneration(request: RecipeRequest, recipe: Recipe): RecipeRequest {
  const { products_text: _rawProducts, ...values } = request;
  return { ...values, products: [...(recipe.input_products ?? request.products)] };
}

const RECIPE_CACHE = "smartbite-current";
const IMPORT_UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
type RecipeStorage = Pick<Storage, "getItem" | "setItem">;
type PendingRecipeImport = { recipe: Recipe; source: RecipeRequest; owner: string; importKey: string };

export const recipeOwner = (value: string) => value.trim().toLowerCase();

// Порядок свойств не меняет точное содержимое повторяемого запроса.
export function recipeImportBody(recipe: Recipe, source: RecipeRequest): string {
  return JSON.stringify({
    source,
    recipe: {
      title: recipe.title, ingredients: recipe.ingredients, steps: recipe.steps,
      preparation_time_minutes: recipe.preparation_time_minutes,
      missing_products: recipe.missing_products,
      estimated_difficulty: recipe.estimated_difficulty ?? null,
    },
  }, (_key, value: unknown) => value && typeof value === "object" && !Array.isArray(value)
    ? Object.fromEntries(Object.entries(value).sort(([left], [right]) => left.localeCompare(right, "en")))
    : value);
}

function cachedRecipeImport(storage: RecipeStorage): PendingRecipeImport | null {
  const raw = storage.getItem(RECIPE_CACHE);
  if (!raw || raw.length > 200_000) return null;
  const value = JSON.parse(raw);
  if (!value || typeof value.owner !== "string" || !value.recipe || value.recipe.id != null
    || typeof value.recipe.title !== "string" || !Array.isArray(value.recipe.ingredients)
    || !Array.isArray(value.recipe.steps) || !Array.isArray(value.recipe.missing_products)
    || !value.source || !["from_products", "preferences"].includes(value.source.mode)
    || !Array.isArray(value.source.products) || !Array.isArray(value.source.preferences)
    || !Array.isArray(value.source.exclusions) || !Array.isArray(value.source.equipment)) return null;
  return value;
}

// После выхода незавершённая операция доступна только прежнему подтверждённому владельцу.
export function pendingRecipeImport(storage: RecipeStorage, owner: string): PendingRecipeImport | null {
  try {
    const value = cachedRecipeImport(storage);
    return value && recipeOwner(value.owner) === recipeOwner(owner)
      && typeof value.importKey === "string" && IMPORT_UUID.test(value.importKey) ? value : null;
  } catch { return null; }
}

export function prepareRecipeImport(
  storage: RecipeStorage, recipe: Recipe, source: RecipeRequest, owner: string,
  newKey: () => string, replaceDeletedKey?: string,
): { body: string; key: string } {
  const message = "Не удалось подготовить безопасное сохранение. Разрешите хранение данных этой вкладки и повторите попытку.";
  try {
    const normalizedOwner = recipeOwner(owner);
    const cached = cachedRecipeImport(storage);
    const body = recipeImportBody(recipe, source);
    if (!normalizedOwner || !cached || recipe.id != null
      || recipeImportBody(cached.recipe, cached.source) !== body
      || (recipeOwner(cached.owner) !== normalizedOwner && cached.owner !== "anonymous")
      || (cached.owner === "anonymous" && cached.importKey != null)
      || (cached.importKey != null && (typeof cached.importKey !== "string" || !IMPORT_UUID.test(cached.importKey)))
      || (replaceDeletedKey !== undefined && cached.importKey !== replaceDeletedKey)) throw new Error(message);
    const key = replaceDeletedKey !== undefined ? newKey() : cached.importKey ?? newKey();
    if (!IMPORT_UUID.test(key) || key === replaceDeletedKey) throw new Error(message);
    const record = JSON.stringify({ ...cached, owner: normalizedOwner, importKey: key });
    storage.setItem(RECIPE_CACHE, record);
    if (storage.getItem(RECIPE_CACHE) !== record) throw new Error(message);
    return { body, key };
  } catch { throw new Error(message); }
}
