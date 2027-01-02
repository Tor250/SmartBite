import type { Recipe, RecipeRequest } from "./recipe-library";
import { libraryAvailability } from "./recipe-library";
import { libraryReturn } from "./library-filters";
import type { ProfileEditorDraft } from "./ProfilePage";

export type RequestDraft = {
  mode: Recipe["mode"]; products: string; description: string; preferences: string; exclusions: string;
  minimum: number; maximum: number; equipment: string[]; context: string;
  provider: "default" | "gemini" | "qwen"; aiReview: boolean;
};
export type RecoveryContext = {
  owner: string; route: string; editReturn: string | null;
  recipe: Recipe | null; source: RecipeRequest | null; draft: RequestDraft | null;
  profileDraft?: ProfileEditorDraft | null;
  notes: { review: string; liked: boolean | null; suitable: boolean | null;
    taste: number | null; clarity: number | null; instruction: string;
    refinement: "adjust" | "clarify"; section: "cooking" | "review" | "refine" };
};

export const EMPTY_RECOVERY_NOTES: RecoveryContext["notes"] = { review: "", liked: null,
  suitable: null, taste: null, clarity: null, instruction: "", refinement: "adjust", section: "cooking" };

export function copyRecovery(value: RecoveryContext): RecoveryContext {
  const raw = JSON.stringify(value);
  if (!value.owner || raw.length > 200000) throw new Error("Не удалось подготовить контекст повторного входа.");
  return JSON.parse(raw);
}

export function recoveryRoute(path: string, search: string, editing = false): string {
  if (search.length > 4096) search = "";
  const library = libraryReturn(path + (search ? "?" + search : ""));
  if (library) return library;
  if (["/profile", "/feedback", "/help"].includes(path)) return path;
  if (/^\/recipes\/(current|[1-9]\d*)$/.test(path)) {
    const params = new URLSearchParams(search), back = libraryReturn(params.get("return_to"));
    return path + (back ? "?return_to=" + encodeURIComponent(back) : "");
  }
  return path === "/" && editing ? "/?edit=request" : "/";
}

export function checkedRecoveryRecipe(original: Recipe, source: RecipeRequest, value: unknown): Recipe {
  if (original.id != null) {
    const item = value as Recipe | null;
    if (!item || item.id !== original.id || libraryAvailability(item) !== "available"
      || typeof item.title !== "string" || !item.title || !Array.isArray(item.ingredients) || !item.ingredients.length
      || !Array.isArray(item.steps) || !item.steps.length || typeof item.is_saved !== "boolean") {
      throw new Error("Не удалось подтвердить содержимое рецепта.");
    }
    return { ...item, presentation_receipt: null };
  }
  if (!value || typeof value !== "object" || (value as { valid?: unknown }).valid !== true) {
    throw new Error("Не удалось подтвердить повторную проверку рецепта.");
  }
  // Тело незавершённого импорта остаётся прежним: его ключ нельзя использовать с другим содержимым.
  return { ...original, mode: source.mode, id: null, is_saved: false,
    presentation_receipt: null, review_status: "not_requested" };
}
