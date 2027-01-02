"use client";

import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { menuDay, menuUrl } from "./library-filters";
import { localDay } from "./recipe-week";
import { weekForDate } from "./week-archive";
import { meals, shift } from "./week-menu";
import { accountWeeks, readAccountPlan, samePlanEntries, writeAccountPlan, type AccountPage, type AccountPlan } from "./week-account";
import { appendWeeks, calendarLabel, changeWeek, planRecipes, weekListAfter, WeekChanged, type WeekChange } from "./week-screen";
import type { HistoryItem } from "./recipe-library";

type Props = { token: string; date: string | null; disabled: boolean;
  onDate: (date: string) => void; onOpen: (item: HistoryItem, returnTo: string) => void };
type Scope = { token: string; date: string | null; disabled: boolean };
type Snapshot = { scope: Scope; plan: AccountPlan; page: AccountPage | null; recipes: Map<number, HistoryItem | null> };

export default function WeekPlansPage({ token, date, disabled, onDate, onOpen }: Props) {
  const [today] = useState(localDay);
  const selected = date === null ? today : menuDay(date) ? date : null;
  const week = selected ? weekForDate(selected) : null;
  const [input, setInput] = useState(selected || "");
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [locked, setLocked] = useState(false);
  const [notice, setNotice] = useState<{ scope: Scope; text: string; error?: boolean } | null>(null);
  const operation = useRef<AbortController | null>(null);
  const identity = useRef<Scope>({ token, date, disabled });
  if (identity.current.token !== token || identity.current.date !== date || identity.current.disabled !== disabled) {
    identity.current = { token, date, disabled };
  }
  const scope = identity.current;
  const current = snapshot?.scope === scope ? snapshot : null;
  const client = (path: string, init?: RequestInit) => api(path, init, token);
  const active = (controller: AbortController) => {
    try { return !!token && !disabled && identity.current === scope && operation.current === controller
      && sessionStorage.getItem("smartbite-token") === token; }
    catch { return false; }
  };
  const live = (controller: AbortController) => active(controller) && !controller.signal.aborted;
  const recipes = (plan: AccountPlan, controller: AbortController) => planRecipes(
    (path, signal) => api(path, { signal }, token), plan.entries, controller.signal);
  const message = (text: string, error = false) => setNotice({ scope, text, error });

  useEffect(() => { setInput(selected || ""); }, [selected]);

  useEffect(() => {
    operation.current?.abort(); operation.current = null;
    setBusy(false);
    if (!token || !week || disabled) return;
    const controller = new AbortController(); operation.current = controller;
    if (!active(controller)) { controller.abort(); operation.current = null; return; }
    let loaded: AccountPlan | null = null;
    const timer = setTimeout(() => {
      if (!active(controller)) return;
      controller.abort();
      message(loaded ? "Неделя открыта, но рецепты загружаются слишком долго. Обновите меню."
        : "Меню загружается слишком долго. Повторите загрузку.", true);
    }, 25000);
    setBusy(true); setNotice(null);
    const listing = accountWeeks(client, null, controller.signal).catch(() => null);
    Promise.all([readAccountPlan(client, week, controller.signal), listing]).then(async ([plan, page]) => {
      if (!live(controller)) return;
      loaded = plan;
      const state = { scope, plan, page, recipes: new Map<number, HistoryItem | null>() };
      setSnapshot(state); setLocked(false);
      const items = await recipes(plan, controller);
      if (!live(controller)) return;
      setSnapshot({ ...state, recipes: items });
      const notes = [page ? "" : "Список недель пока недоступен. Можно открыть неделю по дате.",
        [...items.values()].some(item => !item) ? "Некоторые рецепты недоступны. Обновите меню, чтобы проверить их ещё раз." : ""];
      message(notes.filter(Boolean).join(" "));
    }).catch(() => {
      if (!active(controller)) return;
      message(loaded ? "Неделя открыта, но рецепты пока не удалось прочитать. Можно обновить меню."
        : "Не удалось открыть меню аккаунта. Проверьте соединение и повторите загрузку.", true);
    }).finally(() => {
      clearTimeout(timer);
      if (active(controller)) { operation.current = null; setBusy(false); }
      controller.abort();
    });
    return () => { clearTimeout(timer); controller.abort(); if (operation.current === controller) operation.current = null; };
    // Черновика и фоновой записи нет. Читаем при смене страницы либо явном обновлении.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope, week, revision]);

  async function mutate(change: WeekChange) {
    if (!current || operation.current || locked || !week) return;
    const controller = new AbortController(); operation.current = controller;
    if (!live(controller)) { operation.current = null; return; }
    let writing = false, confirmed = false;
    const timer = setTimeout(() => {
      if (!active(controller)) return;
      controller.abort();
      if (writing && !confirmed) setLocked(true);
      message(confirmed ? "Изменение сохранено. Рецепты пока не удалось обновить; нажмите «Обновить меню»."
        : writing ? "Сохранение не подтверждено. Обновите меню перед следующей правкой."
          : "Меню загружается слишком долго. Изменение не отправлено.", !confirmed);
    }, 25000);
    setBusy(true); setNotice(null);
    try {
      const fresh = await readAccountPlan(client, week, controller.signal);
      if (!live(controller)) return;
      const entries = changeWeek(fresh, current.plan, change);
      const changed = !samePlanEntries(fresh.entries, entries);
      if (changed && (change.kind === "remove" || change.kind === "clear")) {
        const prompt = change.kind === "clear" ? "Очистить всё меню недели " + week + "? Рецепты останутся в книге."
          : "Убрать запись из меню на " + calendarLabel(week, Math.floor(change.slot / 3))
            + ", " + meals[change.slot % 3].toLowerCase() + "? Сам рецепт останется в книге.";
        if (!window.confirm(prompt) || !live(controller)) return;
      }
      let plan = fresh;
      if (changed) {
        writing = true;
        plan = await writeAccountPlan(client, week, fresh.version, entries, controller.signal);
      }
      if (!live(controller)) return;
      confirmed = true;
      const state = { scope, plan, page: current.page ? weekListAfter(current.page, plan) : null,
        recipes: new Map<number, HistoryItem | null>() };
      setSnapshot(state); setLocked(false);
      const success = changed ? "Изменение сохранено в аккаунте." : "Эта правка уже есть в меню аккаунта.";
      message(success);
      const items = await recipes(plan, controller);
      if (live(controller)) {
        setSnapshot({ ...state, recipes: items });
        if ([...items.values()].some(item => !item)) message(success + " Некоторые рецепты пока недоступны.");
      }
    } catch (error) {
      if (!active(controller)) return;
      const rejected = error instanceof ApiError && [401, 403, 422].includes(error.status);
      if (confirmed) message("Изменение сохранено. Рецепты пока не удалось обновить; нажмите «Обновить меню».");
      else if (error instanceof WeekChanged) {
        setLocked(true); message("Эта запись изменилась на другом устройстве. Обновите меню перед следующей правкой.", true);
      } else if (writing && !rejected) {
        setLocked(true); message("Сохранение не подтверждено или меню изменилось. Нажмите «Обновить меню», чтобы проверить результат. Повторной записи не было.", true);
      } else message(rejected ? error.message : "Не удалось прочитать меню перед правкой. Изменение не отправлено; попробуйте снова.", true);
    } finally {
      clearTimeout(timer);
      if (active(controller)) { operation.current = null; setBusy(false); }
      controller.abort();
    }
  }

  async function more() {
    if (!current?.page?.next_before || operation.current) return;
    const controller = new AbortController(); operation.current = controller;
    if (!live(controller)) { operation.current = null; return; }
    const timer = setTimeout(() => {
      if (!active(controller)) return;
      controller.abort(); message("Список загружается слишком долго. Уже открытые недели сохранены.", true);
    }, 25000);
    setBusy(true); setNotice(null);
    try {
      const page = await accountWeeks(client, current.page.next_before, controller.signal);
      if (live(controller)) setSnapshot({ ...current, page: appendWeeks(current.page, page) });
    } catch { if (active(controller)) message("Не удалось загрузить более ранние недели. Уже открытый список сохранён.", true); }
    finally {
      clearTimeout(timer);
      if (active(controller)) { operation.current = null; setBusy(false); }
      controller.abort();
    }
  }

  const readOnly = disabled || busy || locked || !current;
  const navigate = (value: string) => { if (!operation.current && menuDay(value)) onDate(value); };
  const label = (slot: number) => week ? calendarLabel(week, Math.floor(slot / 3)) + " · " + meals[slot % 3] : "";
  if (!token) return null;
  return <section className="week-account-page" aria-labelledby="account-menu-title">
    <div className="week-page-heading"><div><p className="section-overline">ВАШИ ПЛАНЫ</p><h1 id="account-menu-title">Меню недели</h1></div>
      <a className="button button-outline" href="/favorites">Выбрать рецепт из книги</a>
    </div>
    <p>Меню хранится в аккаунте. Добавить блюдо можно со страницы сохранённого рецепта. Количество и отметка о готовке сохраняются после выбора.</p>
    <div className="week-row week-page-dates">
      <label className="field">Любой день нужной недели
        <input type="date" min="0001-01-01" max="9999-12-31" value={input} disabled={disabled || busy}
          onChange={event => setInput(event.currentTarget.value)} />
      </label>
      <button className="button button-outline" type="button" disabled={disabled || busy || !menuDay(input)} onClick={() => navigate(input)}>Открыть неделю</button>
      <button className="text-button" type="button" disabled={disabled || busy} onClick={() => navigate(localDay())}>Текущая неделя</button>
      <button className="text-button" type="button" disabled={disabled || busy || !week} onClick={() => setRevision(value => value + 1)}>Обновить меню</button>
    </div>
    {!week ? <p role="alert">В адресе указана неверная дата. Выберите существующий день.</p> : <>
      <div className="week-row week-page-period"><h2>{calendarLabel(week, 0)} — {calendarLabel(week, 6)}</h2>
        <div className="week-row">
          <button className="text-button" type="button" disabled={disabled || busy || !menuDay(shift(week, -7))} onClick={() => navigate(shift(week, -7))}>← Предыдущая</button>
          <button className="text-button" type="button" disabled={disabled || busy || !menuDay(shift(week, 7))} onClick={() => navigate(shift(week, 7))}>Следующая →</button>
        </div>
      </div>
      {busy && <p role="status">Обновляем меню…</p>}
      {notice?.scope === scope && notice.text && <p role={notice.error ? "alert" : "status"}>{notice.text}</p>}
      {locked && <p role="status">Перед новой правкой перечитайте меню. Автоматического повтора записи нет.</p>}
      {current && (current.plan.entries.length ? <>
        <div className="account-week-grid">
          {Array.from({ length: 7 }, (_, day) => <section key={day} className="account-week-day" aria-label={calendarLabel(week, day)}>
            <h3>{["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][day]} · {calendarLabel(week, day)}</h3>
            {meals.map((name, meal) => {
              const slot = day * 3 + meal, row = current.plan.entries.find(entry => entry.slot === slot);
              const item = row?.id ? current.recipes.get(row.id) : null;
              return <div key={meal} className="account-week-meal"><h4>{name}</h4>
                {!row ? <p className="account-week-empty">Пока свободно</p> : <>
                  {item ? <button className="text-button account-week-recipe" type="button" disabled={disabled || busy}
                    onClick={() => { if (!operation.current && selected) onOpen(item, menuUrl(selected)); }}>{item.title} ↗</button>
                    : <p>{row.id === null ? "Рецепт удалён" : busy ? "Открываем рецепт…" : "Рецепт недоступен"}</p>}
                  {item && !item.is_saved && <p className="recipe-footnote">Рецепт убран из избранного. Чтобы менять количество и готовность, сохраните его в книгу снова.</p>}
                  <label className="field">Полных рецептов
                    <select aria-label={"Количество: " + label(slot)} value={row.batches}
                      disabled={readOnly || !item?.is_saved} onChange={event => void mutate({ kind: "batches", slot, value: Number(event.currentTarget.value) })}>
                      {Array.from({ length: 10 }, (_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}
                    </select>
                  </label>
                  <label className="account-week-done"><input type="checkbox" aria-label={"Приготовлено: " + label(slot)} checked={row.done}
                    disabled={readOnly || !item?.is_saved} onChange={event => void mutate({ kind: "done", slot, value: event.currentTarget.checked })} /> Приготовлено</label>
                  <button className="text-button" aria-label={"Убрать: " + label(slot)} type="button" disabled={readOnly}
                    onClick={() => void mutate({ kind: "remove", slot })}>Убрать из меню</button>
                </>}
              </div>;
            })}
          </section>)}
        </div>
        <button className="text-button" type="button" disabled={readOnly} onClick={() => void mutate({ kind: "clear" })}>Очистить неделю</button>
      </> : <div className="library-empty"><h3>На эту неделю пока ничего не запланировано</h3><p>Откройте рецепт из книги и выберите «В меню недели».</p></div>)}
      {current?.page && <section className="account-week-history" aria-label="Сохранённые недели аккаунта"><h2>Сохранённые недели</h2>
        {current.page.items.length ? <ul>{current.page.items.map(item => <li key={item.week}>
          <button className="text-button" type="button" disabled={disabled || busy} onClick={() => navigate(item.week)}>
            {calendarLabel(item.week, 0)} — {calendarLabel(item.week, 6)} · записей: {item.dishes}
          </button>
        </li>)}</ul> : <p>{current.page.next_before
          ? "Открытые недели удалены. Можно загрузить более ранние."
          : "Сохранённых планов пока нет."}</p>}
        {current.page.next_before && <button className="button button-outline" type="button" disabled={disabled || busy} onClick={() => void more()}>Более ранние недели</button>}
      </section>}
    </>}
  </section>;
}
