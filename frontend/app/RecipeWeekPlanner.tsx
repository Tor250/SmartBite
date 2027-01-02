"use client";

import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { menuUrl } from "./library-filters";
import { meals } from "./week-menu";
import { readAccountPlan, writeAccountPlan } from "./week-account";
import { containsTarget, localDay, recipeTarget, sameTarget, withRecipe, type RecipeTarget } from "./recipe-week";

type Props = { token: string; recipeId: number | null; saved: boolean; disabled: boolean };
type Scope = Props;
type Notice = { scope: Scope; text: string; error?: boolean };

export default function RecipeWeekPlanner({ token, recipeId, saved, disabled }: Props) {
  const [open, setOpen] = useState(false);
  const [date, setDate] = useState(localDay);
  const [meal, setMeal] = useState("1");
  const [batches, setBatches] = useState("1");
  const [busy, setBusy] = useState(false);
  const [uncertain, setUncertain] = useState<RecipeTarget | null>(null);
  const [completed, setCompleted] = useState<RecipeTarget | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [readyScope, setReadyScope] = useState<Scope | null>(null);
  const operation = useRef<AbortController | null>(null);
  const identity = useRef<Scope>({ token, recipeId, saved, disabled });
  if (identity.current.token !== token || identity.current.recipeId !== recipeId
    || identity.current.saved !== saved || identity.current.disabled !== disabled) {
    identity.current = { token, recipeId, saved, disabled };
  }
  const scope = identity.current;
  const ready = readyScope === scope;
  const available = !!token && saved && recipeId !== null;
  const target = recipeTarget(date, Number(meal), recipeId, Number(batches));
  const live = (controller: AbortController) => {
    try { return available && !disabled && identity.current === scope && !controller.signal.aborted
      && sessionStorage.getItem("smartbite-token") === token; }
    catch { return false; }
  };

  useEffect(() => {
    operation.current?.abort(); operation.current = null;
    setOpen(false); setBusy(false); setUncertain(null); setCompleted(null); setNotice(null);
    setReadyScope(scope);
    return () => { operation.current?.abort(); operation.current = null; };
  }, [scope]);

  function change(field: "date" | "meal" | "batches", value: string) {
    if (operation.current || uncertain || disabled) return;
    if (field === "date") setDate(value);
    if (field === "meal") setMeal(value);
    if (field === "batches") setBatches(value);
    setNotice(null); setCompleted(null);
  }

  async function perform() {
    if (!ready || operation.current || !target || sameTarget(completed, target)) return;
    const controller = new AbortController();
    if (!live(controller)) return;
    const checking = !!uncertain;
    const selected = uncertain || target;
    const client = (path: string, init?: RequestInit) => api(path, init, token);
    operation.current = controller; setBusy(true); setNotice(null);
    let writing = false;
    try {
      const plan = await readAccountPlan(client, selected.week, controller.signal);
      if (!live(controller)) return;
      if (containsTarget(plan, selected)) {
        setUncertain(null); setCompleted(selected);
        setNotice({ scope, text: "Рецепт уже в меню: " + selected.date + ", " + meals[selected.slot % 3].toLowerCase() + "." });
        return;
      }
      if (checking) {
        setUncertain(null);
        setNotice({ scope, text: "Меню перечитано. В выбранном месте сейчас другой рецепт или пусто. Можно добавить рецепт ещё раз; занятое место потребует подтверждения." });
        return;
      }
      const existing = plan.entries.find(row => row.slot === selected.slot);
      if (existing && (!window.confirm("На " + selected.date + ", " + meals[selected.slot % 3].toLowerCase()
        + " уже есть запись" + (existing.id === null ? " с удалённым рецептом" : "")
        + ". Заменить её этим рецептом? Другие приёмы пищи останутся без изменений.") || !live(controller))) return;
      writing = true;
      await writeAccountPlan(client, selected.week, plan.version, withRecipe(plan, selected), controller.signal);
      if (!live(controller)) return;
      setUncertain(null); setCompleted(selected);
      setNotice({ scope, text: "Добавлено в меню: " + selected.date + ", " + meals[selected.slot % 3].toLowerCase() + "." });
    } catch (error) {
      if (!live(controller)) return;
      const rejected = error instanceof ApiError && [401, 403, 422].includes(error.status);
      if (writing && !rejected) setUncertain(selected);
      setNotice({ scope, error: true, text: writing && !rejected
        ? "Сохранение не подтверждено или меню изменилось на другом устройстве. Проверьте сохранение перед новой попыткой. Рецепт остался на экране."
        : error instanceof ApiError && [401, 403].includes(error.status)
          ? "Для изменения меню нужно снова войти и подтвердить почту. Рецепт остался на экране."
          : writing && error instanceof ApiError && error.status === 422 ? "Не удалось изменить меню. " + error.message
            : writing ? "Не удалось добавить рецепт. Проверьте, что он ещё сохранён в вашей книге, и попробуйте снова."
            : "Не удалось прочитать меню. Проверьте соединение и попробуйте снова." });
    } finally {
      if (operation.current === controller) operation.current = null;
      if (live(controller)) setBusy(false);
      controller.abort();
    }
  }

  if (!token) return null;
  if (!available) return <p className="recipe-footnote">Чтобы добавить рецепт в меню недели, сначала сохраните его в книгу.</p>;
  return <section className="recipe-week" aria-label="Рецепт в недельном меню">
    <button className="button button-outline" type="button" disabled={!ready || disabled || busy}
      aria-expanded={open && ready} aria-controls="recipe-week-controls" onClick={() => setOpen(value => !value)}>В меню недели</button>
    {open && ready && <div id="recipe-week-controls" className="recipe-week-panel">
      <h2>Когда приготовим?</h2>
      <p>Меню хранится в аккаунте. Выберите день и приём пищи.</p>
      <div className="week-row">
        <label className="field">День
          <input type="date" min="0001-01-01" max="9999-12-31" value={date} disabled={disabled || busy || !!uncertain}
            onChange={event => change("date", event.currentTarget.value)} />
        </label>
        <label className="field">Приём пищи
          <select value={meal} disabled={disabled || busy || !!uncertain} onChange={event => change("meal", event.currentTarget.value)}>
            {meals.map((name, index) => <option key={name} value={index}>{name}</option>)}
          </select>
        </label>
        <label className="field">Количество полных рецептов
          <input type="number" min="1" max="10" step="1" value={batches} disabled={disabled || busy || !!uncertain}
            onChange={event => change("batches", event.currentTarget.value)} />
        </label>
      </div>
      <p className="recipe-footnote">Например, 2 — двойное количество всех ингредиентов. Количество порций в самом рецепте не меняется.</p>
      <button className="button button-primary" type="button"
        disabled={disabled || busy || !target || sameTarget(completed, target)} onClick={() => void perform()}>
        {busy ? "Проверяем меню…" : uncertain ? "Проверить сохранение" : "Добавить в меню"}
      </button>
      {!target && <p role="status">Укажите корректный день и количество от 1 до 10.</p>}
      {notice?.scope === scope && <p role={notice.error ? "alert" : "status"}>{notice.text}</p>}
      <p><a href={target ? menuUrl(target.date) : "/menu"}>Открыть меню на эту неделю</a></p>
    </div>}
  </section>;
}
