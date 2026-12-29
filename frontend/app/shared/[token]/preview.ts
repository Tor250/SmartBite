import type { Metadata } from "next";
import { cache } from "react";
import { isShareToken, publicRecipe, type SharedRecipe, type Snapshot } from "./public-recipe";

function apiOrigin() {
  // Адрес задаёт окружение сервера. Host, заголовки прокси и URL клиента не участвуют.
  const host = process.env.SMARTBITE_SHARED_API_HOST;
  if (host === "test-api") return "http://test-api:8000";
  if (host === "127.0.0.1" || process.env.NODE_ENV === "development") return "http://127.0.0.1:8000";
  return "http://backend:8000";
}

// React объединяет запросы от generateMetadata и страницы только в рамках
// одного рендера. При следующем открытии заново проверяем действие ссылки.
export const readSharedRecipe = cache(async (token: string): Promise<Snapshot> => {
  if (!isShareToken(token)) return { kind: "unavailable" };
  try {
    const response = await fetch(`${apiOrigin()}/api/shared/recipes/${token}`, {
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
      signal: AbortSignal.timeout(3500),
    });
    if (response.status === 404 || response.status === 410) return { kind: "unavailable" };
    if (response.ok) {
      const recipe = publicRecipe(await response.json());
      if (recipe) return { kind: "available", recipe };
    }
  } catch {
    // При недоступности внутреннего API браузер попробует обычный публичный путь.
  }
  return { kind: "retry" };
});

function compact(text: string, limit: number) {
  const chars = Array.from(text.replace(/\s+/gu, " ").trim());
  return chars.length <= limit ? chars.join("") : chars.slice(0, limit - 1).join("").trimEnd() + "…";
}

function describe(recipe: SharedRecipe) {
  const minutes = recipe.preparation_time_minutes;
  const time = minutes ? `${minutes} мин · ` : "";
  const ingredients = recipe.ingredients.slice(0, 4).map(item => item.name).join(", ");
  return compact(`${time}Ингредиенты: ${ingredients}${recipe.ingredients.length > 4 ? "…" : "."}`, 160);
}

export function previewMetadata(snapshot: Snapshot): Metadata {
  const recipe = snapshot.kind === "available" ? snapshot.recipe : null;
  const title = recipe ? compact(recipe.title, 90)
    : snapshot.kind === "unavailable" ? "Рецепт недоступен" : "Рецепт по ссылке";
  const description = recipe ? describe(recipe) : snapshot.kind === "unavailable"
    ? "Эта ссылка больше не работает или рецепт удалён."
    : "Откройте ссылку, чтобы посмотреть рецепт.";
  return {
    title: `${title} — SmartBite`,
    description,
    robots: { index: false, follow: false, noarchive: true },
    referrer: "no-referrer",
    openGraph: { type: "website", siteName: "SmartBite", locale: "ru_RU", title, description },
    twitter: { card: "summary", title, description },
  };
}
