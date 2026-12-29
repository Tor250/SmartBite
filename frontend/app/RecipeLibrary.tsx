"use client";

import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import RecipeTags from "./RecipeTags";
import { useRouter, useSearchParams } from "next/navigation";
import { api } from "./api";
import { HistoryItem, effectiveDifficulty, libraryAvailability } from "./recipe-library";
import { DIFFICULTY } from "./recipe-context";
import {
  TAGS, type Tag, DEFAULT_LIBRARY_TIMEZONE, LIBRARY_FILTER_GROUPS, LIBRARY_FILTER_TYPES, type LibraryFilterGroup, type LibraryFilters,
  readLibraryFilters, libraryParams, libraryUrl, libraryTimezone, hasLibraryFilters, validateLibraryFilters,
  libraryFilterGroups, withoutLibraryFilter,
} from "./library-filters";

type RecipePage = { tags?: Record<string, Tag[]>; items: HistoryItem[]; total: number; pages: number; page: number; page_size: number };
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

export default function RecipeLibrary({ token, kind, onOpen, onNew }: {
  token: string; kind: "saved" | "history"; onOpen: (item: HistoryItem, returnTo?: string) => void; onNew: () => void;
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
  const [groups, setGroups] = useState(() => libraryFilterGroups(selected));
  const [filtersOpen, setFiltersOpen] = useState(false);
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
  const activeGroups = libraryFilterGroups(selected);
  const sorted = Boolean(selected.sort && selected.sort !== "newest");
  const dirtyFilters = draftFilters !== selectedFilters;
  const hasAppliedOptions = activeGroups.length > 0 || sorted;
  useEffect(() => { setBrowserTimezone(libraryTimezone()); }, []);
  useEffect(() => { setQuery(q); }, [q, kind, token]);
  useEffect(() => {
    const next = readLibraryFilters(new URLSearchParams(selectedFilters));
    setFilters(next); setGroups(libraryFilterGroups(next)); setFilterError("");
  }, [selectedFilters, kind, token]);
  useEffect(() => { setFiltersOpen(false); }, [kind, token]);
  useEffect(() => {
    if (query.trim() === q || (filtersOpen && dirtyFilters)) return;
    const timer = setTimeout(() => router.replace(libraryUrl(path, query, 1, selected), { scroll: false }), 300);
    return () => clearTimeout(timer);
  }, [query, q, filtersOpen, dirtyFilters, path, selected, router]);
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
    if (!filtersOpen) {
      router.replace(libraryUrl(path, query, 1, selected), { scroll: false });
      return;
    }
    const applied = { ...filters, timezone: filters.timezone || browserTimezone || DEFAULT_LIBRARY_TIMEZONE };
    const problem = validateLibraryFilters(applied);
    setFilterError(problem);
    if (problem) return;
    setGroups(libraryFilterGroups(applied));
    setFiltersOpen(false);
    focusControl("library-filter-toggle");
    router.replace(libraryUrl(path, query, 1, applied), { scroll: false });
  }
  function change(key: keyof LibraryFilters, value: string) {
    setFilters((current) => ({ ...current, [key]: value })); setFilterError("");
  }
  function focusControl(id: string) {
    if (typeof document !== "undefined") document.getElementById(id)?.focus();
  }
  function addFilter(value: string) {
    const group = LIBRARY_FILTER_TYPES.find((key) => key === value);
    if (group) setGroups((current) => current.includes(group) ? current : [...current, group]);
  }
  function removeFilter(group: LibraryFilterGroup) {
    setGroups((current) => current.filter((value) => value !== group));
    setFilters((current) => withoutLibraryFilter(current, group));
    setFilterError("");
    focusControl("library-filter-type");
  }
  function reset() {
    setQuery(""); setFilters(readLibraryFilters(new URLSearchParams())); setGroups([]); setFilterError("");
    setFiltersOpen(false);
    focusControl("library-filter-toggle");
    router.replace(path, { scroll: false });
  }
  function renderFilter(group: LibraryFilterGroup) {
    switch (group) {
      case "tag": return <label className="field"><span>Метка рецепта</span>
        <select value={filters.tag || "any"} onChange={event => change("tag", event.target.value)}>
          <option value="any">Все рецепты</option>
          {Object.entries(TAGS).map(([id, label]) => <option value={id} key={id}>{label}</option>)}
        </select>
      </label>;
      case "taste": return <><label className="field"><span>Моя оценка вкуса</span><select value={filters.taste || "any"} onChange={(e) => change("taste", e.target.value)}><option value="any">Все рецепты</option><option value="high">4–5 — высокая оценка</option><option value="medium">3 — средняя оценка</option><option value="low">1–2 — низкая оценка</option><option value="unrated">Вкус ещё не оценён</option></select></label><small>Ваша оценка после приготовления. Она не зависит от сложности блюда.</small></>;
      case "mode": return <><label className="field"><span>Как подбирали рецепт</span><select value={filters.mode || "any"} onChange={(e) => change("mode", e.target.value)}><option value="any">Любой режим</option><option value="from_products">Из того, что есть</option><option value="preferences">По настроению</option></select></label></>;
      case "date": return <><div className="filter-range"><label className="field"><span>С даты</span><input aria-label="Дата создания с" type="date" value={filters.created_from} max={filters.created_to || undefined} onChange={(e) => change("created_from", e.target.value)} /></label><label className="field"><span>По дату</span><input aria-label="Дата создания по" type="date" value={filters.created_to} min={filters.created_from || undefined} onChange={(e) => change("created_to", e.target.value)} /></label></div><small>Обе даты включены. Можно указать только одну. Часовой пояс: {filters.timezone || browserTimezone || DEFAULT_LIBRARY_TIMEZONE}.</small></>;
      case "difficulty": return <><label className="field"><span>Какие оценки показывать</span><select value={filters.difficulty_state || "any"} onChange={(e) => change("difficulty_state", e.target.value)}><option value="any">Все рецепты</option><option value="rated">С оценкой</option><option value="unknown">Без оценки</option></select></label><div className="filter-range">{(["min", "max"] as const).map((edge) => <label className="field" key={edge}><span>{edge === "min" ? "От" : "До"}</span><select aria-label={edge === "min" ? "Сложность от" : "Сложность до"} value={filters[`difficulty_${edge}`]} onChange={(e) => change(`difficulty_${edge}`, e.target.value)}><option value="">Любая</option>{DIFFICULTY.map((label, index) => <option key={label} value={index + 1}>{index + 1} — {label}</option>)}</select></label>)}</div><small>Личная оценка имеет приоритет.</small></>;
      case "kcal": return <><label className="field"><span>Какие расчёты показывать</span><select value={filters.kcal_state || "any"} onChange={(e) => change("kcal_state", e.target.value)}><option value="any">Все рецепты</option><option value="complete">С полным расчётом</option><option value="unknown">Без полного расчёта</option></select></label><div className="filter-range">{(["min", "max"] as const).map((edge) => <label className="field" key={edge}><span>{edge === "min" ? "От, ккал" : "До, ккал"}</span><input aria-label={edge === "min" ? "Калории от" : "Калории до"} type="number" min="0" max="4000000" step="0.1" value={filters[`kcal_${edge}`]} onChange={(e) => change(`kcal_${edge}`, e.target.value)} placeholder="Любые" /></label>)}</div><small>По полному расчёту КБЖУ, сохранённому в рецепте, с учётом числа порций.</small></>;
      case "time": return <><div className="filter-range">{(["min", "max"] as const).map((edge) => <label className="field" key={edge}><span>{edge === "min" ? "От, мин" : "До, мин"}</span><input aria-label={edge === "min" ? "Время от" : "Время до"} type="number" min="1" max="1440" step="1" value={filters[`time_${edge}`]} onChange={(e) => change(`time_${edge}`, e.target.value)} placeholder="Любое" /></label>)}</div><small>Приблизительное время из рецепта.</small></>;
      case "protein":
      case "fat":
      case "carbs": {
        const title = { protein: "Белки", fat: "Жиры", carbs: "Углеводы" }[group];
        return <>
          <div className="filter-range">{(["min", "max"] as const).map((edge) => <label className="field" key={edge}>
            <span>{edge === "min" ? "От, г" : "До, г"}</span>
            <input aria-label={`${title} ${edge === "min" ? "от" : "до"}, граммов на порцию`} type="number" min="0" max="400000" step="any"
              value={filters[`${group}_${edge}`]} onChange={(e) => change(`${group}_${edge}`, e.target.value)} placeholder="Любые" />
          </label>)}</div>
          <small>По полному расчёту КБЖУ в сохранённом рецепте.</small>
        </>;
      }
    }
  }
  return <section className="library-panel" aria-labelledby="library-title">
    <div className="library-heading">
      <div><p className="section-overline">ВАШИ РЕЦЕПТЫ</p><h1 id="library-title">{kind === "saved" ? "Избранное" : "История генераций"}</h1>
        <p>{loading ? "Загружаем…" : data ? `${data.total} рецептов` : "Личная коллекция"}</p></div>
      <div className="library-heading-actions">
        {kind === "saved" && <Link className="button button-outline" href="/recommendations">Идеи из книги</Link>}
        <button className="button button-primary" type="button" onClick={onNew}>Новый рецепт ↗</button>
      </div>
    </div>
    <form className="library-filter-form library-filter-builder" onSubmit={apply}>
      <div className="library-filter-bar">
        <label className="field library-search"><span>Найти рецепт</span><input type="search" value={query} maxLength={100} onChange={(event) => setQuery(event.target.value)} placeholder="Название или ингредиент" /></label>
        <button className="button button-outline" id="library-filter-toggle" type="button" aria-expanded={filtersOpen}
          aria-controls="library-filter-editor" onClick={() => setFiltersOpen((open) => !open)}>
          {filtersOpen ? "Скрыть фильтры" : hasAppliedOptions || dirtyFilters ? "Фильтры и сортировка" : "+ Добавить фильтр"}
        </button>
        {(filtered || sorted || dirtyFilters) && <button className="text-button library-reset" type="button" onClick={reset}>Сбросить</button>}
      </div>
      {hasAppliedOptions && <p className="library-filter-summary">
        <strong>Применено:</strong> {[...activeGroups.map((group) => LIBRARY_FILTER_GROUPS[group].label), ...(sorted ? ["Сортировка"] : [])].join(" · ")}
      </p>}
      <div id="library-filter-editor" hidden={!filtersOpen}>
        {filtersOpen && <>
          <div className="library-filter-pickers">
            <label className="field" htmlFor="library-filter-type"><span>Тип фильтра</span>
              <select id="library-filter-type" value="" onChange={(event) => addFilter(event.target.value)} disabled={groups.length === LIBRARY_FILTER_TYPES.length}>
                <option value="" disabled>Добавить фильтр…</option>
                {LIBRARY_FILTER_TYPES.map((group) => <option key={group} value={group} disabled={groups.includes(group)}>{LIBRARY_FILTER_GROUPS[group].label}</option>)}
              </select>
            </label>
            <label className="field"><span>Сортировка</span><select value={filters.sort || "newest"} onChange={(e) => change("sort", e.target.value)}><option value="newest">Сначала новые</option><option value="oldest">Сначала старые</option><option value="time_asc">Быстрее готовить</option><option value="difficulty_asc">Проще готовить</option><option value="kcal_asc">Меньше калорий на порцию</option><option value="protein_desc">Больше белка на порцию</option></select></label><small>Без оценки или полного расчёта — в конце. Личная сложность имеет приоритет.</small>
          </div>
          {groups.length > 0 && <div className="library-filter-grid">{groups.map((group) =>
            <fieldset key={group} data-filter-type={group}>
              <legend>{LIBRARY_FILTER_GROUPS[group].label}</legend>
              {renderFilter(group)}
              <button type="button" className="text-button library-remove-filter" aria-label={`Убрать фильтр: ${LIBRARY_FILTER_GROUPS[group].label}`} onClick={() => removeFilter(group)}>Убрать фильтр</button>
            </fieldset>)}</div>}
          {filterError && <p className="error-box" role="alert">{filterError}</p>}
          <div className="filter-actions"><button className="button button-secondary" type="submit">Применить фильтры</button></div>
        </>}
      </div>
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
        const tags = data.tags?.[String(item.id)];
        return <div className="library-entry" key={item.id}>
          <button className="library-card" type="button" onClick={() => onOpen(item, libraryUrl(path, q, page, selected))}><span className="library-card-top">{item.mode === "from_products" ? "Из того, что есть" : "По настроению"}<span aria-hidden="true">↗</span></span><h2>{item.title}</h2><p>{item.ingredients.map((ingredient) => ingredient.name).join(" · ")}</p><small>{difficulty == null ? "Сложность без оценки" : DIFFICULTY[difficulty - 1]}{item.personal_difficulty != null && " · ваша оценка"} · {item.kcal_per_serving == null ? "КБЖУ не сохранены полностью" : `≈ ${item.kcal_per_serving} ккал/порц. (${item.nutrition_servings} порц.)`}</small>{hasMacros && <small>Б {item.protein_per_serving} · Ж {item.fat_per_serving} · У {item.carbs_per_serving} г/порц.</small>}<small>{taste === null ? "Вкус ещё не оценён" : `Моя оценка вкуса: ${taste}/5`}</small><span className="library-card-bottom">{item.preparation_time_minutes ? `Около ${item.preparation_time_minutes} мин` : "Время не указано"}{item.is_saved && <span>В избранном ✓</span>}</span></button>
          {tags && <RecipeTags recipeId={item.id} token={token} title={item.title} value={tags}
            refresh={() => setRetry(value => value + 1)} />}
        </div>;
      })}</div>
      <nav className="pagination" aria-label="Страницы рецептов"><button className="button button-outline" disabled={page <= 1} onClick={() => router.push(libraryUrl(path, q, page - 1, selected))}>← Назад</button><span>Страница {page} из {data.pages}</span><button className="button button-outline" disabled={page >= data.pages} onClick={() => router.push(libraryUrl(path, q, page + 1, selected))}>Далее →</button></nav>
    </> : !error && <div className="library-empty"><h2>{filtered ? "Ничего не нашлось" : kind === "saved" ? "Здесь будут любимые рецепты" : "Начнём с первого рецепта"}</h2><p>{filtered ? "Измените поиск или диапазоны фильтров." : kind === "saved" ? 'Откройте рецепт и нажмите "Сохранить в книгу".' : "Если история включена в профиле, новые рецепты появятся здесь автоматически."}</p>{filtered && <button className="text-button" type="button" onClick={reset}>Сбросить поиск и фильтры</button>}<button className="button button-outline" type="button" onClick={onNew}>Подобрать рецепт</button>{page > 1 && <Link href={libraryUrl(path, q, 1, selected)}>Первая страница</Link>}</div>}
  </section>;
}
