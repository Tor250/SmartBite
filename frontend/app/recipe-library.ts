export type Recipe = {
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
