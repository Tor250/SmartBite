"use client";

import SkipLink from "../SkipLink";

import { FormEvent, useState } from "react";
import { api, generationErrorMessage } from "../api";
import RecipePresented from "../RecipePresented";
import RequestRestrictions from "../RequestRestrictions";
import { PRODUCT_INPUT_HINT } from "../product-input";

type Recipe = {
  input_products?: string[];
  presentation_receipt?: string | null;
  title: string;
  ingredients: { name: string; quantity: string | null }[];
  preparation_time_minutes: number | null;
  steps: { instruction: string; duration_minutes: number | null }[];
  warning: string;
  generator: "demo" | "ai";
};

function parseProducts(value: string): string[] {
  return value
    .split(/[\n,;]+/)
    .map((item) => item.trim())
    .filter(Boolean);
}

export default function MvpPage() {
  const [products, setProducts] = useState("");
  const [exclusions, setExclusions] = useState("");
  const [comment, setComment] = useState("");
  const [recipe, setRecipe] = useState<Recipe | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError("");
    try {
      if (!products.trim()) throw new Error("Добавьте хотя бы один продукт.");
      const result = await api<Recipe>("/api/v1/mvp/recipes/generate", {
        method: "POST",
        body: JSON.stringify({ products: [], products_text: products.trim(), exclusions: parseProducts(exclusions), request_context: comment.trim() || null }),
      });
      setRecipe(result);
    } catch (caught) {
      setError(caught instanceof Error ? generationErrorMessage(caught, "Не удалось получить рецепт.") : "Сервис сейчас недоступен. Попробуйте ещё раз.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="mvp-page" data-design="editorial">
      <SkipLink contentId="mvp-main" />
      <header className="mvp-header">
        <a className="mvp-brand" href="/mvp" aria-label="SmartBite — MVP">
          <span className="brand-name">SmartBite</span>
        </a>
        <span className="mvp-edition">Демонстрационная версия</span>
      </header>

      <main id="mvp-main" tabIndex={-1} className="main-content">
      <section className="mvp-intro">
        <p className="mvp-eyebrow">SMARTBITE · ПОДБОР РЕЦЕПТА</p>
        <h1>Что можно приготовить?</h1>
        <p>Перечислите продукты, которые есть дома. SmartBite подготовит рецепт из этого списка.</p>
      </section>

      <div className="mvp-layout">
        <form className="mvp-form" onSubmit={generate}>
          <label htmlFor="mvp-products">Продукты</label>
          <textarea
            id="mvp-products"
            value={products}
            onChange={(event) => setProducts(event.target.value)}
            placeholder="Например: картофель, яйца, зелень"
            rows={4}
            maxLength={4000}
          />
          <p className="mvp-hint">{PRODUCT_INPUT_HINT}</p>
          <label htmlFor="mvp-comment">Пожелания к рецепту <span>(необязательно)</span></label>
          <textarea id="mvp-comment" value={comment} onChange={(event) => setComment(event.target.value)} maxLength={1000} rows={4} placeholder="Опишите своими словами: на сколько человек, какого вкуса хочется и что ещё учесть." />
          <p className="mvp-hint">Можно дополнить пожелания и подобрать рецепт ещё раз.</p>
          <RequestRestrictions value={exclusions} onChange={setExclusions} id="mvp-exclusions" />
          <p className="mvp-limit-note">Проверка учитывает только названия из ограниченного словаря. Она не выявляет скрытые компоненты и следы перекрёстного загрязнения и не является медицинской гарантией.</p>
          <button className="mvp-submit" type="submit" disabled={loading}>
            {loading ? "Подбираем рецепт…" : "Подобрать рецепт"}
            <span aria-hidden="true">↗</span>
          </button>
          <p className="mvp-note">Рецепт не сохраняется в истории. Ввод и исход запроса хранятся в закрытом журнале диагностики до 7 дней; не указывайте пароли и коды доступа.</p>
          {error && <p className="mvp-error" role="alert">{error}</p>}
        </form>

        <section id="mvp-recipe-result" className={`mvp-result${recipe ? " has-recipe" : ""}`} aria-live="polite">
          {recipe ? (
            <>
              <RecipePresented receipt={recipe.presentation_receipt} elementId="mvp-recipe-result" />
              <div className="mvp-result-kicker">ВАШ РЕЦЕПТ</div>
              <h2>{recipe.title}</h2>
              {!!recipe.input_products?.length && <p className="mvp-hint"><strong>Распознаны продукты:</strong> {recipe.input_products.join(", ")}</p>}
              {recipe.preparation_time_minutes && <p className="mvp-time">Около {recipe.preparation_time_minutes} минут</p>}
              <div className="mvp-recipe-grid">
                <section>
                  <h3>Ингредиенты</h3>
                  <ul className="mvp-ingredients">
                    {recipe.ingredients.map((item, index) => (
                      <li key={`${item.name}-${index}`}><span>{item.name}</span><small>{item.quantity ?? ""}</small></li>
                    ))}
                  </ul>
                </section>
                <section>
                  <h3>Приготовление</h3>
                  <ol className="mvp-steps">
                    {recipe.steps.map((step, index) => <li key={index}><b>{String(index + 1).padStart(2, "0")}</b><span>{step.instruction}</span></li>)}
                  </ol>
                </section>
              </div>
              <p className="mvp-safety-note">{recipe.warning}</p>
              <p className="mvp-generator-label">{recipe.generator === "ai" ? "Сформировано генератором рецептов" : "Демонстрационный режим"}</p>
            </>
          ) : (
            <div className="mvp-empty">
              <div className="mvp-orbit" aria-hidden="true"><span>✳</span></div>
              <p className="mvp-eyebrow">РЕЦЕПТ ПОЯВИТСЯ ЗДЕСЬ</p>
              <h2>Начнём с продуктов</h2>
              <p>Укажите, что есть дома, и получите рецепт с ингредиентами и шагами приготовления.</p>
            </div>
          )}
        </section>
      </div>
      </main>
      <footer className="mvp-footer">SmartBite · Подбор рецепта из имеющихся продуктов</footer>
    </div>
  );
}
