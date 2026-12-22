"use client";

import { useEffect, useId, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { decodeSavedLabels, filterSavedLabels, labelFactText, ManualLabelValues, StoredLabelState, visibleLabels } from "./saved-labels";

export default function SavedLabelPicker({ token, contextKey, ingredientName, disabled, onChoose }: {
  token: string; contextKey: string; ingredientName: string; disabled: boolean;
  onChoose: (label: ManualLabelValues) => boolean;
}) {
  const id = "saved-labels-" + useId(), ownerKey = JSON.stringify([token, contextKey]);
  const [openedFor, setOpenedFor] = useState<string | null>(null);
  const opened = openedFor === ownerKey;
  const [search, setSearch] = useState(ingredientName), [revision, setRevision] = useState(0);
  const [appliedSearch, setAppliedSearch] = useState(ingredientName);
  const [state, setState] = useState<StoredLabelState | null>(null);
  const [appliedFor, setAppliedFor] = useState<string | null>(null);
  const opener = useRef<HTMLButtonElement>(null), searchInput = useRef<HTMLInputElement>(null);
  const alive = useRef(false), choose = useRef(onChoose); choose.current = onChoose;
  const scope = useRef({ ownerKey, revision, opened, disabled, search, appliedSearch });
  scope.current = { ownerKey, revision, opened, disabled, search, appliedSearch };
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { if (opened) searchInput.current?.focus({ preventScroll: true }); }, [opened, ownerKey]);
  function owns() {
    if (!alive.current || scope.current.ownerKey !== ownerKey) return false;
    try { return !!token && window.sessionStorage.getItem("smartbite-token") === token; } catch { return false; }
  }
  useEffect(() => {
    if (!opened || !token) return;
    const controller = new AbortController(); let active = true;
    const identity = { owner: token, context: contextKey, query: appliedSearch, revision };
    const current = () => active && !controller.signal.aborted && owns()
      && scope.current.opened && scope.current.revision === revision && scope.current.appliedSearch === appliedSearch;
    setState({ ...identity, status: "loading" });
    const query = new URLSearchParams({ q: appliedSearch });
    void api<unknown>("/api/nutrition/saved-labels?" + query, { signal: controller.signal }, token)
      .then((value) => current() ? decodeSavedLabels(value) : null)
      .then((data) => { if (data && current()) setState({ ...identity, status: "ready", data }); })
      .catch((error) => { if (current()) setState({ ...identity, status: "error",
        authRequired: error instanceof ApiError && (error.status === 401 || error.status === 403) }); });
    return () => { active = false; controller.abort(); };
  }, [opened, ownerKey, token, contextKey, appliedSearch, revision]);
  function close() {
    if (!owns()) return;
    setOpenedFor(null);
    if (opener.current?.isConnected) opener.current.focus({ preventScroll: true });
  }
  function toggle() {
    if (!owns() || scope.current.disabled) return;
    if (scope.current.opened) { close(); return; }
    setSearch(ingredientName); setAppliedSearch(ingredientName); setAppliedFor(null); setRevision((value) => value + 1); setOpenedFor(ownerKey);
  }
  function find() {
    if (!owns() || !scope.current.opened || scope.current.disabled) return;
    setAppliedSearch(scope.current.search); setRevision((value) => value + 1); setAppliedFor(null);
  }
  const draftChanged = search !== appliedSearch;
  const view = visibleLabels(state, token, contextKey, appliedSearch, revision);
  const data = !draftChanged && view.status === "ready" ? view.data : null;
  const matches = data ? filterSavedLabels(data.items, search) : [];
  if (!token) return null;
  return <div className="saved-label-picker">
    <button ref={opener} className="button button-outline" type="button" disabled={disabled}
      aria-expanded={opened} aria-controls={id} onClick={toggle}>
      {opened ? "Скрыть список этикеток" : "Взять этикетку из моих рецептов"}
    </button>
    {appliedFor === ownerKey && !opened && <p className="nutrition-note" role="status">Этикетка подставлена. Проверьте массу и пересчитайте КБЖУ.</p>}
    {opened && <section id={id} aria-labelledby={id + "-title"} aria-busy={view.status === "loading"}
      onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); } }}>
      <h4 id={id + "-title"}>Этикетки из моих рецептов</h4>
      <p className="nutrition-note">Это значения, введённые вами на 100 г. Сверьте название и цифры со своей упаковкой. Масса и порции не копируются.</p>
      <label className="field" htmlFor={id + "-search"}><span>Найти свою этикетку</span>
        <input ref={searchInput} id={id + "-search"} type="search" maxLength={200} disabled={disabled} value={search}
          onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); find(); } }}
          onChange={(event) => { if (owns() && !scope.current.disabled) setSearch(event.target.value); }} />
      </label>
      <button type="button" className="button button-outline" disabled={disabled || !draftChanged && view.status === "loading"} onClick={find}>Найти этикетку</button>
      {draftChanged && <p role="status">Нажмите «Найти этикетку», чтобы применить поиск к сохранённым рецептам.</p>}
      {!draftChanged && view.status === "loading" && <p role="status">Загружаем ваши этикетки…</p>}
      {!draftChanged && view.status === "error" && <div role="alert" className="error-box">
        <p>{view.authRequired ? "Для сохранённых этикеток войдите в аккаунт заново. Можно продолжить ручной ввод." : "Не удалось загрузить ваши этикетки. Можно повторить запрос или ввести значения вручную."}</p>
        <button type="button" className="text-button" disabled={disabled} onClick={() => {
          if (owns() && scope.current.opened && !scope.current.disabled) setRevision((value) => value + 1);
        }}>Повторить загрузку этикеток</button>
      </div>}
      {data && <>
        <p className="nutrition-note">До {data.item_limit} разных этикеток из {data.recipe_limit} последних ваших рецептов с ручными этикетками.
          {data.limited && " Показана ограниченная часть сохранённых этикеток."}</p>
        <p role="status">Показано по этому поиску: {matches.length}.</p>
        {matches.length ? <ul className="saved-label-list">{matches.map((item) => <li key={item.key}>
          <button type="button" className="button button-outline" disabled={disabled} onClick={() => {
            if (!owns() || !scope.current.opened || scope.current.disabled || scope.current.revision !== revision || scope.current.search !== search) return;
            const label = { name: item.name, kcal: item.kcal, protein: item.protein, fat: item.fat, carbs: item.carbs };
            if (choose.current(label)) { setAppliedFor(ownerKey); close(); }
          }}><strong>{item.name}</strong>
            <span>На 100 г: {labelFactText(item.kcal)} ккал · Б {labelFactText(item.protein)} г · Ж {labelFactText(item.fat)} г · У {labelFactText(item.carbs)} г</span>
            <span>Рецепт от <time dateTime={item.recipe_created_at}>{new Date(item.recipe_created_at.replace(/(\.\d{3})\d+(?=Z|\+00:00$)/, "$1")).toLocaleDateString("ru-RU")}</time></span>
            <span>Использовать эту этикетку</span>
          </button>
        </li>)}</ul> : <p>{data.has_sources ? "По этому названию этикетки не нашлись. Измените поиск; старые рецепты за пределами указанного лимита не просматриваются." : "В сохранённых рецептах пока нет ручных этикеток. Введите значения с упаковки и сохраните КБЖУ рецепта."}</p>}
        <button type="button" className="text-button" disabled={disabled} onClick={() => {
          if (owns() && scope.current.opened && !scope.current.disabled) setRevision((value) => value + 1);
        }}>Обновить свои этикетки</button>
      </>}
    </section>}
  </div>;
}
