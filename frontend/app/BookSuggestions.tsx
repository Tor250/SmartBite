"use client";

import { useEffect, useState } from "react";
import { api } from "./api";
import type { HistoryItem } from "./recipe-library";
import {
  bookReasonLabels, receiveBookSuggestions, visibleBookSuggestions,
} from "./book-suggestions";
import type { BookSuggestionsResponse, BookSuggestionsState } from "./book-suggestions";

type BookSuggestionsProps = {
  token: string;
  returnTo: string;
  onOpen: (item: HistoryItem, returnTo?: string) => void;
  onIdea?: () => void;
};

type BookSuggestionsViewProps = Omit<BookSuggestionsProps, "token"> & {
  state: BookSuggestionsState;
  onRefresh: () => void;
};

export function BookSuggestionsView({ state, returnTo, onOpen, onRefresh, onIdea }: BookSuggestionsViewProps) {
  const loading = state.status === "loading";
  const data = state.status === "ready" ? state.data : null;
  const items = data?.items.slice(0, 3) ?? [];
  return <section className="profile-card" aria-labelledby="book-suggestions-title" aria-busy={loading}>
    <div className="library-heading">
      <h2 id="book-suggestions-title">Что приготовить из вашей книги</h2>
      <button className="button button-outline" type="button" onClick={onRefresh} disabled={loading}>Обновить подбор</button>
    </div>
    <p>Выбираем из последних 200 сохранённых рецептов. Новый рецепт не генерируется.</p>
    {loading && <p role="status">Подбираем рецепты из книги…</p>}
    {state.status === "error" && <div className="error-box" role="alert">
      <p>{state.message}</p>
      <button className="text-button" type="button" onClick={onRefresh}>Повторить</button>
    </div>}
    {data && <>
      {onIdea && <div className="filter-actions">
        <button className="button button-secondary" type="button" onClick={onIdea}>Придумать новый рецепт</button>
        <p>Откроется форма с вашими условиями. {data.personalization_enabled
          ? "При подборе учтём включённые вкусы и оценки."
          : "Персонализация отключена — можно описать пожелания самостоятельно."} Сначала проверьте пожелания и нажмите «Подобрать рецепт».</p>
      </div>}
      {!data.personalization_enabled && <p>Персонализация отключена: показываем сохранённые рецепты.</p>}
      {items.length > 0 ? <>
        <div className="library-grid">{items.map(({ recipe, reasons }) => <button
          className="library-card" type="button" key={recipe.id} onClick={() => onOpen(recipe, returnTo)}
        >
          <span className="library-card-top">Из вашей книги<span aria-hidden="true">↗</span></span>
          <h3>{recipe.title}</h3>
          <p>{recipe.ingredients.map((ingredient) => ingredient.name).join(" · ")}</p>
          <small>{bookReasonLabels(reasons).join(" · ")}</small>
          <span className="library-card-bottom">{recipe.preparation_time_minutes
            ? "Около " + recipe.preparation_time_minutes + " мин" : "Пошаговый рецепт"}</span>
        </button>)}</div>
        <p><small>Проверка состава ограничена и не гарантирует отсутствие скрытых компонентов или перекрёстного загрязнения. Подбор не является медицинской рекомендацией.</small></p>
      </> : data.considered === 0 ? <div className="library-empty">
        <h3>Сохраните первый рецепт</h3>
        <p>Откройте понравившийся рецепт и нажмите «Сохранить в книгу». После этого здесь появится подбор.</p>
        {!onIdea && <a className="button button-outline" href="/">Подобрать новый рецепт</a>}
      </div> : <div className="library-empty">
        <h3>Сейчас нет подходящих рецептов</h3>
        <p>Среди сохранённых рецептов не нашлось подходящих по текущим условиям. Можно сохранить другой рецепт. Исключения и настройки доступны в профиле.</p>
        <a className="text-button" href="/profile">Открыть профиль</a>
      </div>}
    </>}
  </section>;
}

export default function BookSuggestions({ token, returnTo, onOpen, onIdea }: BookSuggestionsProps) {
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState<BookSuggestionsState | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    setState({ token, revision, status: "loading" });
    void receiveBookSuggestions(
      () => api<BookSuggestionsResponse>("/api/recipes/recommendations?limit=3", { signal: controller.signal }, token),
      controller.signal,
      (data) => setState({ token, revision, status: "ready", data }),
      (message) => setState({ token, revision, status: "error", message }),
    );
    return () => controller.abort();
  }, [token, revision]);
  return <BookSuggestionsView
    state={visibleBookSuggestions(state, token, revision)}
    returnTo={returnTo} onOpen={onOpen} onIdea={onIdea} onRefresh={() => setRevision((value) => value + 1)}
  />;
}
