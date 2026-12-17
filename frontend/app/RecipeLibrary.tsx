"use client";

import { useState } from "react";
import { filterRecipes, HistoryItem, LibraryFilter } from "./recipe-library";

type Props = {
  items: HistoryItem[];
  loading: boolean;
  error: string;
  onOpen: (item: HistoryItem) => void;
  onNew: () => void;
  onRetry: () => void;
};

export default function RecipeLibrary({ items, loading, error, onOpen, onNew, onRetry }: Props) {
  const [filter, setFilter] = useState<LibraryFilter>("saved");
  const [query, setQuery] = useState("");
  const recipes = filterRecipes(items, filter, query);

  return <section className="library-panel" aria-labelledby="library-title">
    <div className="library-heading"><div><p className="section-overline">ВАШИ РЕЦЕПТЫ</p><h1 id="library-title">Книга рецептов</h1></div><button className="button button-primary" type="button" onClick={onNew}>Новый рецепт ↗</button></div>
    <div className="library-tools">
      <div className="library-tabs" role="group" aria-label="Рецепты в книге">
        <button type="button" aria-pressed={filter === "saved"} onClick={() => setFilter("saved")}>Сохранённые</button>
        <button type="button" aria-pressed={filter === "all"} onClick={() => setFilter("all")}>Вся история</button>
      </div>
      <label className="library-search"><span>Найти рецепт</span><input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Название или ингредиент" /></label>
    </div>
    {error && <div className="error-box" role="alert">{error}<button className="text-button" type="button" onClick={onRetry}>Повторить загрузку</button></div>}
    {loading ? <p role="status">Загружаем рецепты…</p> : recipes.length ? <div className="library-grid">{recipes.map((item) => <button className="library-card" type="button" key={item.id} onClick={() => onOpen(item)}>
      <span className="library-card-top">{item.mode === "from_products" ? "Из того, что есть" : "По настроению"}<span aria-hidden="true">↗</span></span>
      <h2>{item.title}</h2><p>{item.ingredients.map((ingredient) => ingredient.name).join(" · ")}</p>
      <span className="library-card-bottom">{item.preparation_time_minutes ? `Около ${item.preparation_time_minutes} мин` : "Пошаговый рецепт"}{item.is_saved && <span>В книге ✓</span>}</span>
    </button>)}</div> : !error && <div className="library-empty"><h2>{query.trim() ? "Ничего не нашлось" : filter === "saved" ? "Здесь будут любимые рецепты" : "Начнём с первого рецепта"}</h2><p>{query.trim() ? "Попробуйте другое название или ингредиент." : filter === "saved" ? "Откройте готовый рецепт и нажмите «Сохранить в книгу». Он останется здесь для следующего раза." : "Подберите блюдо — оно автоматически появится в истории аккаунта."}</p><button className="button button-outline" type="button" onClick={onNew}>Подобрать рецепт</button></div>}
  </section>;
}
