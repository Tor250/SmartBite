"use client";

import SkipLink from "../../SkipLink";

import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { DEFAULT_DESIGN } from "../../design-presets";
import { api, ApiError } from "../../api";
import { DIFFICULTY } from "../../recipe-context";
import SharedRecipeActions from "../../SharedRecipeActions";
import ServingCard from "../../ServingCard";
import { isShareToken, publicRecipe, type SharedRecipe, type Snapshot } from "./public-recipe";

const unavailable = "Эта ссылка больше не работает или рецепт удалён.";
const failed = "Не удалось открыть рецепт. Проверьте соединение и повторите попытку.";
type Props = { initial?: { token: string; snapshot: Snapshot } };

export default function SharedRecipeClient({ initial }: Props) {
  const { token } = useParams<{ token: string }>();
  const [result, setResult] = useState<{ token: string; attempt: number; recipe?: SharedRecipe; error?: string } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [theme, setTheme] = useState<"day" | "night">("day");

  // Никогда не показываем снимок или ответ от другой ссылки, даже до useEffect.
  const snapshot = initial?.token === token && attempt === 0 ? initial.snapshot : null;
  const valid = isShareToken(token);
  const shouldFetch = valid && (!snapshot || snapshot.kind === "retry");
  const current = result?.token === token && result.attempt === attempt ? result : null;
  const recipe = snapshot?.kind === "available" ? snapshot.recipe : shouldFetch ? current?.recipe : null;
  const error = shouldFetch ? current?.error : !recipe ? unavailable : null;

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
    if (!shouldFetch) return;
    let active = true;
    const controller = new AbortController();
    setResult({ token, attempt });
    api<unknown>(`/api/shared/recipes/${token}`, { signal: controller.signal, redirect: "error", credentials: "omit" })
      .then((value) => {
        if (!active) return;
        const recipe = publicRecipe(value);
        setResult(recipe ? { token, attempt, recipe } : { token, attempt, error: failed });
      })
      .catch((caught: unknown) => {
        const gone = caught instanceof ApiError && (caught.status === 404 || caught.status === 410);
        if (active) setResult({ token, attempt, error: gone ? unavailable : failed });
      });
    return () => { active = false; controller.abort(); };
  }, [token, attempt, shouldFetch]);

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
      <ServingCard key={token} title={recipe.title} minutes={recipe.preparation_time_minutes ?? null} steps={recipe.steps.length} />
      <p className="recipe-warning">{recipe.warning}</p>
      <SharedRecipeActions key={token} shareToken={token} />
      <a className="button button-dark shared-cta" href="/">Собрать свой рецепт <span>↗</span></a>
    </article> : <section className="shared-empty"><span className="empty-center">✳</span><p className="section-overline">SMARTBITE</p><h1>{error ? "Рецепт недоступен" : "Открываем рецепт…"}</h1><p role={error ? "alert" : "status"}>{error || "Загружаем то, чем с вами поделились."}</p>{error && valid && <p><button className="button button-outline" type="button" onClick={() => setAttempt((value) => value + 1)}>Попробовать ещё раз</button></p>}<a href="/">На главную</a></section>}
    </main>
    <footer className="shared-footer">SmartBite — идеи для кухни, которая у вас есть.</footer>
  </div>;
}
