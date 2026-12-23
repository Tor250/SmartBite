export const DIFFICULTY = ["Легко", "Скорее легко", "Средне", "Скорее сложно", "Сложно"];

export function refinementInstruction(scope: "clarify" | "adjust" | "replace", value: string): string {
  return value.trim() || (scope === "replace" ? "Предложи другой рецепт, сохранив исходные условия подбора." : "");
}

const rangePattern = /Сложность приготовления: от (легко|скорее легко|средне|скорее сложно|сложно) до (легко|скорее легко|средне|скорее сложно|сложно)\./g;

export function readRecipeContext(value: string | null | undefined, difficulty?: number | null, range?: { minimum?: number | null; maximum?: number | null }) {
  const minimum = range?.minimum, maximum = range?.maximum;
  if (typeof minimum === "number" && typeof maximum === "number" && Number.isInteger(minimum) && Number.isInteger(maximum)
      && minimum >= 1 && minimum <= maximum && maximum <= 5) {
    return { text: (value ?? "").trim(), min: minimum, max: maximum };
  }
  let min = difficulty == null ? 1 : 6 - difficulty;
  let max = difficulty == null ? 5 : 6 - difficulty;
  const text = (value ?? "").replace(rangePattern, (_match, from, to) => {
    min = DIFFICULTY.findIndex((label) => label.toLowerCase() === from) + 1;
    max = DIFFICULTY.findIndex((label) => label.toLowerCase() === to) + 1;
    return "";
  }).trim();
  return { text, min, max };
}

// Старые рецепты хранят пожелания в трёх полях; при редактировании ничего не теряем.
export function combineRecipeWishes(description: string, preferences: string, context: string): string {
  return [...new Set([description, preferences, context].map((value) => value.trim()).filter(Boolean))].join("\n");
}

export const PERSONAL_RECIPE_IDEA = "Предложи новый рецепт с учётом моих включённых вкусов и оценок. По возможности отличай его от недавних подборов. Продукты можно докупить.";

export function personalRecipeIdeaWishes(description: string, preferences: string, context: string): string {
  // Набранный текст сохраняется, в том числе пробелы и переносы строк.
  if (!preferences.trim() && !context.trim() && description.trim()) return description;
  return combineRecipeWishes(description, preferences, context) || PERSONAL_RECIPE_IDEA;
}
