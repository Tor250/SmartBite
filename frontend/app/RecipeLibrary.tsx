"use client";

import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import BookSuggestions from "./BookSuggestions";
import { useRouter, useSearchParams } from "next/navigation";
import { api } from "./api";
import { HistoryItem, effectiveDifficulty, libraryAvailability } from "./recipe-library";
import { DIFFICULTY } from "./recipe-context";
import { DEFAULT_LIBRARY_TIMEZONE, LibraryFilters, readLibraryFilters, libraryParams, libraryUrl, libraryTimezone, hasLibraryFilters, validateLibraryFilters } from "./library-filters";

type RecipePage = { items: HistoryItem[]; total: number; pages: number; page: number; page_size: number };
type LibrarySnapshot = {
  owner: string; kind: "saved" | "history"; request: string; revision: number;
  status: "loading" | "ready" | "error"; data: RecipePage | null; error: string;
};

export function UnavailableRecipeCard({ recipeId, token, availability, createdAt, onRefresh }: {
  recipeId: number; token: string; availability: "blocked" | "check_unavailable";
  createdAt?: string | null; onRefresh: () => void;
}) {
  const identity = useRef({ token, recipeId });
  identity.current = { token, recipeId };
  const active = useRef<AbortController | null>(null);
  const mounted = useRef(false);
  const [action, setAction] = useState<{ token: string; recipeId: number; stage: "confirm" | "deleting" | "unknown" } | null>(null);
  const current = action?.token === token && action.recipeId === recipeId ? action : null;
  const created = createdAt && Number.isFinite(Date.parse(createdAt)) ? new Date(createdAt).toLocaleString("ru-RU") : "";
  const sameOwner = () => mounted.current && identity.current.token === token && identity.current.recipeId === recipeId;
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; active.current?.abort(); active.current = null; };
  }, [token, recipeId]);
  async function remove() {
    if (!sameOwner() || active.current || current?.stage !== "confirm") return;
    const controller = new AbortController();
    active.current = controller;
    setAction({ token, recipeId, stage: "deleting" });
    try {
      await api<void>(`/api/recipes/${recipeId}`, { method: "DELETE", signal: controller.signal }, token);
      if (sameOwner() && !controller.signal.aborted) onRefresh();
    } catch {
      if (sameOwner() && !controller.signal.aborted) setAction({ token, recipeId, stage: "unknown" });
    } finally {
      if (active.current === controller) active.current = null;
    }
  }
  return <article className="library-card" style={{ cursor: "default" }} aria-label="Недоступная запись рецепта">
    <h2>{availability === "blocked" ? "Рецепт не прошёл повторную проверку" : "Не удалось проверить рецепт"}</h2>
    <p>{availability === "blocked"
      ? "Состав скрыт: он не прошёл проверку с текущими исключениями профиля и условиями исходного запроса. Запись сохранена."
      : "Проверка временно недоступна. Состав скрыт, запись сохранена. Попробуйте обновить список позже."}</p>
    {created && <small>Создан: {created}</small>}
    <Link href="/profile">Открыть профиль</Link>
    {!current && <button className="text-button" type="button" onClick={() => {
      if (sameOwner()) setAction({ token, recipeId, stage: "confirm" });
    }}>Удалить запись</button>}
    {current?.stage === "confirm" && <div>
      <p>Удалить рецепт из истории и избранного? Общая ссылка на него перестанет работать.</p>
      <button className="button button-outline" type="button" onClick={remove}>Да, удалить запись</button>
      <button className="text-button" type="button" onClick={() => { if (sameOwner()) setAction(null); }}>Отмена</button>
    </div>}
    {current?.stage === "deleting" && <p role="status">Удаляем запись…</p>}
    {current?.stage === "unknown" && <div role="alert">
      <p>Не удалось подтвердить удаление. Обновите список, чтобы проверить, осталась ли запись.</p>
      <button className="text-button" type="button" onClick={() => { if (sameOwner()) onRefresh(); }}>Обновить список</button>
    </div>}
  </article>;
}

export default function RecipeLibrary({ token, kind, onOpen, onNew, onIdea }: {
  token: string; kind: "saved" | "history"; onOpen: (item: HistoryItem, returnTo?: string) => void; onNew: () => void;
  onIdea?: () => void;
}) {
  const router = useRouter();
  const params = useSearchParams();
  const currentParams = params.toString();
  const rawPage = Number(params.get("page") || 1);
  const page = Number.isSafeInteger(rawPage) && rawPage > 0 ? rawPage : 1;
  const q = params.get("q") || "";
  const [browserTimezone, setBrowserTimezone] = useState("");
  const selected = useMemo(() => readLibraryFilters(new URLSearchParams(currentParams), browserTimezone || DEFAULT_LIBRARY_TIMEZONE), [currentParams, browserTimezone]);
  const [query, setQuery] = useState(q);
  const [filters, setFilters] = useState<LibraryFilters>(selected);
  const [filterError, setFilterError] = useState("");
  const [snapshot, setSnapshot] = useState<LibrarySnapshot | null>(null);
  const [retry, setRetry] = useState(0);
  const path = kind === "saved" ? "/favorites" : "/history";
  const requestParams = libraryParams(q, page, selected).toString();
  // Список другого владельца или URL не показывается даже до следующего эффекта.
  const current = snapshot && snapshot.owner === token && snapshot.kind === kind
    && snapshot.request === requestParams && snapshot.revision === retry ? snapshot : null;
  const loading = !current || current.status === "loading";
  const error = current?.status === "error" ? current.error : "";
  const data = current?.status === "ready" ? current.data : null;
  const filtered = Boolean(q || hasLibraryFilters(selected));
  const draftFilters = libraryParams("", 1, filters).toString();
  const selectedFilters = libraryParams("", 1, selected).toString();
  useEffect(() => { setBrowserTimezone(libraryTimezone()); }, []);
  useEffect(() => { setQuery(q); setFilters(selected); setFilterError(""); }, [q, selected, kind]);
  useEffect(() => {
    if (query.trim() === q || draftFilters !== selectedFilters) return;
    const timer = setTimeout(() => router.replace(libraryUrl(path, query, 1, selected), { scroll: false }), 300);
    return () => clearTimeout(timer);
  }, [query, q, draftFilters, selectedFilters, path, selected, router]);
  useEffect(() => {
    if (!browserTimezone) return;
    const controller = new AbortController();
    const identity = { owner: token, kind, request: requestParams, revision: retry };
    setSnapshot({ ...identity, status: "loading", data: null, error: "" });
    const values = new URLSearchParams(requestParams);
    values.set("kind", kind); values.set("page_size", "12");
    api<RecipePage>(`/api/recipes/page?${values}`, { signal: controller.signal }, token)
      .then((result) => { if (!controller.signal.aborted) setSnapshot({ ...identity, status: "ready", data: result, error: "" }); })
      .catch((caught) => { if (!controller.signal.aborted) setSnapshot({
        ...identity, status: "error", data: null,
        error: caught instanceof Error ? caught.message : "Не удалось загрузить рецепты.",
      }); });
    return () => controller.abort();
  }, [token, kind, requestParams, retry, browserTimezone]);
  function apply(event: FormEvent) {
    event.preventDefault();
    const applied = { ...filters, timezone: filters.timezone || browserTimezone || DEFAULT_LIBRARY_TIMEZONE };
    const problem = validateLibraryFilters(applied);
    setFilterError(problem);
    if (!problem) router.replace(libraryUrl(path, query, 1, applied), { scroll: false });
  }
  function change(key: keyof LibraryFilters, value: string) {
    setFilters((current) => ({ ...current, [key]: value })); setFilterError("");
  }
  function reset() {
    setQuery(""); setFilters(readLibraryFilters(new URLSearchParams())); setFilterError("");
    router.replace(path, { scroll: false });
  }
  return <section className="library-panel" aria-labelledby="library-title">
    <div className="library-heading"><div><p className="section-overline">ВАШИ РЕЦЕПТЫ</p><h1 id="library-title">{kind === "saved" ? "Избранное" : "История генераций"}</h1><p>{loading ? "Загружаем…" : data ? `${data.total} рецептов` : "Личная коллекция"}</p></div><button className="button button-primary" type="button" onClick={onNew}>Новый рецепт ↗</button></div>
    {kind === "saved" && !filtered && page === 1 && <BookSuggestions token={token} returnTo={libraryUrl(path, q, page, selected)} onOpen={onOpen} onIdea={onIdea} />}
    <form className="library-filter-form" onSubmit={apply}>
      <label className="field library-search"><span>Найти рецепт</span><input type="search" value={query} maxLength={100} onChange={(event) => setQuery(event.target.value)} placeholder="Название или ингредиент" /></label>
      <div className="library-filter-grid">
        <fieldset><legend>Порядок рецептов</legend><label className="field"><span>Сортировка</span><select value={filters.sort || "newest"} onChange={(e) => change("sort", e.target.value)}><option value="newest">Сначала новые</option><option value="oldest">Сначала старые</option><option value="time_asc">Быстрее готовить</option><option value="difficulty_asc">Проще готовить</option><option value="kcal_asc">Меньше калорий на порцию</option><option value="protein_desc">Больше белка на порцию</option></select></label><small>Без оценки или полного расчёта — в конце. Личная сложность имеет приоритет.</small></fieldset>
        <fieldset><legend>Вкус блюда</legend><label className="field"><span>Моя оценка вкуса</span><select value={filters.taste || "any"} onChange={(e) => change("taste", e.target.value)}><option value="any">Все рецепты</option><option value="high">4–5 — высокая оценка</option><option value="medium">3 — средняя оценка</option><option value="low">1–2 — низкая оценка</option><option value="unrated">Вкус ещё не оценён</option></select></label><small>Ваша оценка после приготовления. Она не зависит от сложности блюда.</small></fieldset>
        <fieldset><legend>Режим подбора</legend><label className="field"><span>Как подбирали рецепт</span><select value={filters.mode || "any"} onChange={(e) => change("mode", e.target.value)}><option value="any">Любой режим</option><option value="from_products">Из того, что есть</option><option value="preferences">По настроению</option></select></label></fieldset>
        <fieldset><legend>Дата создания</legend><div className="filter-range"><label className="field"><span>С даты</span><input aria-label="Дата создания с" type="date" value={filters.created_from} max={filters.created_to || undefined} onChange={(e) => change("created_from", e.target.value)} /></label><label className="field"><span>По дату</span><input aria-label="Дата создания по" type="date" value={filters.created_to} min={filters.created_from || undefined} onChange={(e) => change("created_to", e.target.value)} /></label></div><small>Обе даты включены. Можно указать только одну. Часовой пояс: {filters.timezone || browserTimezone || DEFAULT_LIBRARY_TIMEZONE}.</small></fieldset>
        <fieldset><legend>Сложность</legend><label className="field"><span>Какие оценки показывать</span><select value={filters.difficulty_state || "any"} onChange={(e) => change("difficulty_state", e.target.value)}><option value="any">Все рецепты</option><option value="rated">С оценкой</option><option value="unknown">Без оценки</option></select></label><div className="filter-range">{(["min", "max"] as const).map((edge) => <label className="field" key={edge}><span>{edge === "min" ? "От" : "До"}</span><select aria-label={edge === "min" ? "Сложность от" : "Сложность до"} value={filters[`difficulty_${edge}`]} onChange={(e) => change(`difficulty_${edge}`, e.target.value)}><option value="">Любая</option>{DIFFICULTY.map((label, index) => <option key={label} value={index + 1}>{index + 1} — {label}</option>)}</select></label>)}</div><small>Личная оценка имеет приоритет.</small></fieldset>
        <fieldset><legend>Калории на порцию</legend><label className="field"><span>Какие расчёты показывать</span><select value={filters.kcal_state || "any"} onChange={(e) => change("kcal_state", e.target.value)}><option value="any">Все рецепты</option><option value="complete">С полным расчётом</option><option value="unknown">Без полного расчёта</option></select></label><div className="filter-range">{(["min", "max"] as const).map((edge) => <label className="field" key={edge}><span>{edge === "min" ? "От, ккал" : "До, ккал"}</span><input aria-label={edge === "min" ? "Калории от" : "Калории до"} type="number" min="0" max="4000000" step="0.1" value={filters[`kcal_${edge}`]} onChange={(e) => change(`kcal_${edge}`, e.target.value)} placeholder="Любые" /></label>)}</div><small>По полному расчёту КБЖУ, сохранённому в рецепте, с учётом числа порций.</small></fieldset>
        <fieldset><legend>Время приготовления</legend><div className="filter-range">{(["min", "max"] as const).map((edge) => <label className="field" key={edge}><span>{edge === "min" ? "От, мин" : "До, мин"}</span><input aria-label={edge === "min" ? "Время от" : "Время до"} type="number" min="1" max="1440" step="1" value={filters[`time_${edge}`]} onChange={(e) => change(`time_${edge}`, e.target.value)} placeholder="Любое" /></label>)}</div><small>Приблизительное время из рецепта.</small></fieldset>
      </div>
      <details className="library-macro-filters" open={(["protein_min", "protein_max", "fat_min", "fat_max", "carbs_min", "carbs_max"] as const).some((key) => filters[key].trim()) || undefined}>
        <summary>Белки, жиры и углеводы на порцию</summary>
        <p>По полному расчёту КБЖУ, сохранённому в рецепте. Можно указать только одну границу. Это фильтры вашей коллекции, а не рекомендации по питанию.</p>
        <div className="library-filter-grid">{([["protein", "Белки"], ["fat", "Жиры"], ["carbs", "Углеводы"]] as const).map(([key, title]) => <fieldset key={key}>
          <legend>{title} на порцию</legend>
          <div className="filter-range">{(["min", "max"] as const).map((edge) => <label className="field" key={edge}>
            <span>{edge === "min" ? "От, г" : "До, г"}</span>
            <input aria-label={`${title} ${edge === "min" ? "от" : "до"}, граммов на порцию`} type="number" min="0" max="400000" step="any" value={filters[`${key}_${edge}`]} onChange={(e) => change(`${key}_${edge}`, e.target.value)} placeholder="Любые" />
          </label>)}</div>
        </fieldset>)}</div>
      </details>
      {filterError && <p className="error-box" role="alert">{filterError}</p>}
      <div className="filter-actions"><button className="button button-secondary" type="submit">Применить фильтры</button><button className="text-button" type="button" onClick={reset}>Сбросить</button></div>
    </form>
    {error && <div className="error-box" role="alert">{error}<button className="text-button" type="button" onClick={() => setRetry(retry + 1)}>Повторить загрузку</button></div>}
    {loading ? <p role="status">Загружаем рецепты…</p> : !error && data?.items.length ? <>
      <div className="library-grid">{data.items.map((item) => {
        const availability = libraryAvailability(item);
        if (availability !== "available") return <UnavailableRecipeCard key={`${token}:${item.id}`} token={token}
          recipeId={item.id} availability={availability} createdAt={item.created_at} onRefresh={() => {
            if (data.items.length === 1 && page > 1) router.replace(libraryUrl(path, q, page - 1, selected), { scroll: false });
            else setRetry((value) => value + 1);
          }} />;
        const difficulty = effectiveDifficulty(item);
        const taste = typeof item.taste_score === "number" && Number.isInteger(item.taste_score)
          && item.taste_score >= 1 && item.taste_score <= 5 ? item.taste_score : null;
        const macros = [item.protein_per_serving, item.fat_per_serving, item.carbs_per_serving];
        const hasMacros = macros.every((value) => typeof value === "number" && Number.isFinite(value) && value >= 0);
        return <button className="library-card" type="button" key={item.id} onClick={() => onOpen(item, libraryUrl(path, q, page, selected))}><span className="library-card-top">{item.mode === "from_products" ? "Из того, что есть" : "По настроению"}<span aria-hidden="true">↗</span></span><h2>{item.title}</h2><p>{item.ingredients.map((ingredient) => ingredient.name).join(" · ")}</p><small>{difficulty == null ? "Сложность без оценки" : DIFFICULTY[difficulty - 1]}{item.personal_difficulty != null && " · ваша оценка"} · {item.kcal_per_serving == null ? "КБЖУ не сохранены полностью" : `≈ ${item.kcal_per_serving} ккал/порц. (${item.nutrition_servings} порц.)`}</small>{hasMacros && <small>Б {item.protein_per_serving} · Ж {item.fat_per_serving} · У {item.carbs_per_serving} г/порц.</small>}<small>{taste === null ? "Вкус ещё не оценён" : `Моя оценка вкуса: ${taste}/5`}</small><span className="library-card-bottom">{item.preparation_time_minutes ? `Около ${item.preparation_time_minutes} мин` : "Время не указано"}{item.is_saved && <span>В избранном ✓</span>}</span></button>;
      })}</div>
      <nav className="pagination" aria-label="Страницы рецептов"><button className="button button-outline" disabled={page <= 1} onClick={() => router.push(libraryUrl(path, q, page - 1, selected))}>← Назад</button><span>Страница {page} из {data.pages}</span><button className="button button-outline" disabled={page >= data.pages} onClick={() => router.push(libraryUrl(path, q, page + 1, selected))}>Далее →</button></nav>
    </> : !error && <div className="library-empty"><h2>{filtered ? "Ничего не нашлось" : kind === "saved" ? "Здесь будут любимые рецепты" : "Начнём с первого рецепта"}</h2><p>{filtered ? "Измените поиск или диапазоны фильтров." : kind === "saved" ? 'Откройте рецепт и нажмите "Сохранить в книгу".' : "Если история включена в профиле, новые рецепты появятся здесь автоматически."}</p>{filtered && <button className="text-button" type="button" onClick={reset}>Сбросить поиск и фильтры</button>}<button className="button button-outline" type="button" onClick={onNew}>Подобрать рецепт</button>{page > 1 && <Link href={libraryUrl(path, q, 1, selected)}>Первая страница</Link>}</div>}
  </section>;
}
