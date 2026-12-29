export type SharedRecipe = {
  title: string;
  estimated_difficulty?: number | null;
  ingredients: { name: string; quantity: string | null }[];
  preparation_time_minutes: number | null;
  steps: { instruction: string; duration_minutes: number | null }[];
  missing_products: string[];
  warning: string;
};

export type Snapshot =
  | { kind: "available"; recipe: SharedRecipe }
  | { kind: "unavailable" }
  | { kind: "retry" };

export function isShareToken(token: string) {
  // Сервер выпускает token_urlsafe(24). Никаких путей и параметров запроса.
  return /^[A-Za-z0-9_-]{32}$/.test(token);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isDuration(value: unknown): value is number | null {
  return value === null || (typeof value === "number" && Number.isSafeInteger(value) && value >= 0);
}

// В клиентские props (включая данные React в HTML) попадают только публичные
// поля, даже если сервер впоследствии расширит ответ или вложенные объекты.
export function publicRecipe(value: unknown): SharedRecipe | null {
  if (!isRecord(value)) return null;
  const { title, ingredients, steps, estimated_difficulty, preparation_time_minutes, missing_products, warning } = value;
  if (typeof title !== "string" || !title.trim() || typeof warning !== "string" ||
      !isDuration(preparation_time_minutes) ||
      (estimated_difficulty != null && (typeof estimated_difficulty !== "number" ||
        !Number.isInteger(estimated_difficulty) || estimated_difficulty < 1 || estimated_difficulty > 5)) ||
      !Array.isArray(missing_products) || !missing_products.every(item => typeof item === "string") ||
      !Array.isArray(ingredients) || !ingredients.length || !Array.isArray(steps) || !steps.length) return null;

  const items: SharedRecipe["ingredients"] = [];
  for (const item of ingredients) {
    if (!isRecord(item) || typeof item.name !== "string" ||
        !(item.quantity === null || typeof item.quantity === "string")) return null;
    items.push({ name: item.name, quantity: item.quantity });
  }
  const instructions: SharedRecipe["steps"] = [];
  for (const step of steps) {
    if (!isRecord(step) || typeof step.instruction !== "string" || !isDuration(step.duration_minutes)) return null;
    instructions.push({ instruction: step.instruction, duration_minutes: step.duration_minutes });
  }
  return {
    title, estimated_difficulty, preparation_time_minutes, missing_products,
    ingredients: items, steps: instructions, warning,
  };
}
