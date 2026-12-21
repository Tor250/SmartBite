"use client";

import SkipLink from "../../SkipLink";

import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { DEFAULT_DESIGN } from "../../design-presets";
import { api, ApiError } from "../../api";
import { DIFFICULTY } from "../../recipe-context";
import SharedRecipeActions from "../../SharedRecipeActions";

type SharedRecipe = {
  title: string;
  estimated_difficulty?: number | null;
  ingredients: { name: string; quantity: string | null }[];
  preparation_time_minutes: number | null;
  steps: { instruction: string; duration_minutes: number | null }[];
  missing_products: string[];
  warning: string;
};

export default function SharedRecipePage() {
  const params = useParams<{ token: string }>();
  const [result, setResult] = useState<{ token: string; attempt: number; recipe?: SharedRecipe; error?: string } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [theme, setTheme] = useState<"day" | "night">("day");
  // При смене ссылки или повторе прежняя карточка скрывается до выполнения эффекта.
  const current = result?.token === params.token && result.attempt === attempt ? result : null;
  const recipe = current?.recipe ?? null;
  const error = current?.error ?? "";

  useEffect(() => {
    if (window.localStorage.getItem("smartbite-theme") === "night") {
      setTheme("night");
      document.body.dataset.theme = "night";
    }
  }, []);

  function toggleTheme() {
    const nextTheme = theme === "day" ? "night" : "day";
    setTheme(nextTheme);
    window.localStorage.setItem("smartbite-theme", nextTheme);
    document.body.dataset.theme = nextTheme;
  }

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    setResult({ token: params.token, attempt });
    api<SharedRecipe>(`/api/shared/recipes/${encodeURIComponent(params.token)}`, { signal: controller.signal })
      .then((value) => { if (active) setResult({ token: params.token, attempt, recipe: value }); })
      .catch((caught: unknown) => {
        if (active) setResult({ token: params.token, attempt, error: caught instanceof ApiError && caught.status === 404
          ? "Эта ссылка больше не работает или рецепт удалён."
          : "Не удалось открыть рецепт. Проверьте соединение и повторите попытку." });
      });
    return () => { active = false; controller.abort(); };
  }, [params.token, attempt]);

  return <div className="shared-page" data-theme={theme} data-design={DEFAULT_DESIGN}>
    <SkipLink contentId="shared-main" />
    <header className="shared-header"><a className="brand" href="/"><span className="brand-name">SmartBite</span></a><span>ИДЕЯ ДЛЯ ВАШЕГО СТОЛА</span><button className="theme-toggle" type="button" onClick={toggleTheme} aria-label={theme === "day" ? "Включить ночную расцветку" : "Включить дневную расцветку"} title={theme === "day" ? "Ночная расцветка" : "Дневная расцветка"}>{theme === "day" ? <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20.2 15.1A8.3 8.3 0 0 1 8.9 3.8 8.5 8.5 0 1 0 20.2 15.1Z" /></svg> : <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M2 12h2m16 0h2M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42" /></svg>}</button></header>
    <main id="shared-main" tabIndex={-1} className="main-content">
    {recipe ? <article className="shared-recipe">
      <p className="section-overline">РЕЦЕПТ, КОТОРЫМ ПОДЕЛИЛИСЬ</p>
      <h1>{recipe.title}</h1>
      {recipe.estimated_difficulty != null && <p className="shared-time">Сложность: {DIFFICULTY[recipe.estimated_difficulty - 1]} · приблизительная оценка рецепта</p>}
      {recipe.preparation_time_minutes && <p className="shared-time">◷ Примерно {recipe.preparation_time_minutes} минут</p>}
      <div className="shared-columns"><section className="recipe-section"><h2><span>01</span> Ингредиенты</h2><ul>{recipe.ingredients.map((item, index) => <li key={`${item.name}-${index}`}><span>{item.name}</span>{item.quantity && <small>{item.quantity}</small>}</li>)}</ul>{recipe.missing_products.length > 0 && <p className="shared-missing">Можно докупить: {recipe.missing_products.join(", ")}</p>}</section>
        <section className="recipe-section"><h2><span>02</span> Приготовление</h2><ol>{recipe.steps.map((step, index) => <li key={`${index}-${step.instruction}`}><i>{String(index + 1).padStart(2, "0")}</i><div>{step.instruction}{step.duration_minutes && <small>{step.duration_minutes} мин</small>}</div></li>)}</ol></section></div>
      <p className="recipe-warning">{recipe.warning}</p>
      <SharedRecipeActions key={params.token} shareToken={params.token} />
      <a className="button button-dark shared-cta" href="/">Собрать свой рецепт <span>↗</span></a>
    </article> : <section className="shared-empty"><span className="empty-center">✳</span><p className="section-overline">SMARTBITE</p><h1>{error ? "Рецепт недоступен" : "Открываем рецепт…"}</h1><p role={error ? "alert" : "status"}>{error || "Загружаем то, чем с вами поделились."}</p>{error && <p><button className="button button-outline" type="button" onClick={() => setAttempt((value) => value + 1)}>Попробовать ещё раз</button></p>}<a href="/">На главную</a></section>}
    </main>
    <footer className="shared-footer">SmartBite — идеи для кухни, которая у вас есть.</footer>
  </div>;
}
