"use client";

import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import type { Entry } from "./week-menu";
import { shift } from "./week-menu";
import { accountWeeks, readAccountPlan, restoredEntries, samePlanEntries, writeAccountPlan,
  type AccountPlan, type AccountPage } from "./week-account";

type Props = { token: string; week: string; rows: Entry[]; active: boolean;
  onRestore: (week: string, rows: Entry[], omitted: number) => void };
type State = { token: string; week: string; plan: AccountPlan | null; page: AccountPage | null };

export default function WeekAccount({ token, week, rows, active, onRestore }: Props) {
  const [state, setState] = useState<State | null>(null);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState(week);
  const [busy, setBusy] = useState(false);
  const [locked, setLocked] = useState(false);
  const [message, setMessage] = useState("");
  const operation = useRef<AbortController | null>(null);
  const identity = useRef({ token, week, active });
  identity.current = { token, week, active };
  const live = (controller: AbortController) => {
    try { return !controller.signal.aborted && identity.current.token === token
      && identity.current.week === week && identity.current.active
      && sessionStorage.getItem("smartbite-token") === token; }
    catch { return false; }
  };
  const current = state?.token === token && state.week === week ? state : null;
  const client = (path: string, init?: RequestInit) => api(path, init, token);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    operation.current?.abort(); operation.current = controller;
    setBusy(true); setMessage("");
    Promise.all([readAccountPlan(client, week, controller.signal), accountWeeks(client, null, controller.signal)])
      .then(([plan, page]) => {
        if (!live(controller)) return;
        setState({ token, week, plan, page });
        if (!page.items.some(item => item.week === selected)) setSelected(week);
        // После неизвестного результата совпадение подтверждает, что сервер сохранил именно этот план.
        if (samePlanEntries(plan.entries, rows)) setLocked(false);
      })
      .catch(() => { if (live(controller)) setMessage("Не удалось загрузить меню аккаунта. План на экране сохранён; попробуйте обновить список."); })
      .finally(() => {
        if (live(controller)) { operation.current = null; setBusy(false); }
        controller.abort();
      });
    return () => { controller.abort(); operation.current?.abort(); operation.current = null; };
    // Изменение черновика не должно перезапрашивать сохранённую версию.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, week, active, revision]);

  async function perform(kind: "save" | "restore" | "more") {
    if (operation.current || !current?.plan || !current.page || !active) return;
    const controller = new AbortController();
    if (!live(controller)) return;
    if (kind === "save") {
      if (locked) return;
      if (current.plan.entries.length && !samePlanEntries(current.plan.entries, rows)) {
        const prompt = rows.length
          ? "Заменить сохранённую в аккаунте неделю " + week + " текущим планом?"
          : "Очистить сохранённую в аккаунте неделю " + week + "?";
        if (!window.confirm(prompt) || !live(controller)) return;
      }
    }
    operation.current = controller; setBusy(true); setMessage("");
    try {
      if (kind === "save") {
        const plan = await writeAccountPlan(client, week, current.plan.version, rows, controller.signal);
        if (!live(controller)) return;
        setState({ ...current, plan }); setLocked(false);
        setMessage("Копия меню сохранена в аккаунте.");
        // Запись уже подтверждена. Сбой обновления списка не превращает её в неудачную запись.
        try {
          const page = await accountWeeks(client, null, controller.signal);
          if (live(controller)) setState({ token, week, plan, page });
        } catch { if (live(controller)) setMessage("Меню сохранено. Список недель пока не обновился."); }
      } else if (kind === "restore") {
        const plan = await readAccountPlan(client, selected, controller.signal);
        if (!live(controller)) return;
        const entries = restoredEntries(plan);
        onRestore(plan.week, entries, plan.entries.length - entries.length);
      } else if (current.page.next_before) {
        const page = await accountWeeks(client, current.page.next_before, controller.signal);
        if (live(controller)) setState({ ...current,
          page: { items: [...current.page.items, ...page.items], next_before: page.next_before } });
      }
    } catch (error) {
      if (!live(controller)) return;
      const invalid = kind === "save" && error instanceof ApiError && error.status === 422;
      if (kind === "save") setLocked(!invalid);
      setMessage(invalid ? error.message : kind === "save"
        ? "Сохранение не подтверждено или неделя уже изменена. Обновите список и откройте сохранённый план перед следующей правкой. Черновик остался на экране."
        : "Не удалось открыть список или план аккаунта. Текущий черновик остался на экране.");
    } finally {
      if (live(controller)) { operation.current = null; setBusy(false); }
    }
  }

  const equal = !!current?.plan && samePlanEntries(current.plan.entries, rows);
  return <section aria-label="Недельное меню в аккаунте" className="week-ideas">
    <h3>Копия меню в аккаунте</h3>
    <p>Сохраните текущую неделю, чтобы открыть её на другом устройстве. Локальный план переносится только по вашей команде.</p>
    <div className="week-row">
      <button className="button button-primary" type="button" disabled={busy || locked || !current?.plan || equal}
        onClick={() => perform("save")}>Сохранить текущую неделю в аккаунте</button>
      <button className="text-button" type="button" disabled={busy} onClick={() => setRevision(v => v + 1)}>Обновить список аккаунта</button>
    </div>
    <div className="week-row">
      <label className="field">Неделя в аккаунте
        <select value={selected} disabled={busy} onChange={event => setSelected(event.currentTarget.value)}>
          {!current?.page?.items.some(item => item.week === week) && <option value={week}>{week} · текущая неделя</option>}
          {current?.page?.items.map(item => <option key={item.week} value={item.week}>
            {item.week} — {shift(item.week, 6)} · блюд: {item.dishes}
          </option>)}
        </select>
      </label>
      <button className="button button-outline" type="button" disabled={busy || !current?.plan}
        onClick={() => perform("restore")}>Открыть выбранную неделю из аккаунта</button>
      {current?.page?.next_before && <button className="text-button" type="button" disabled={busy}
        onClick={() => perform("more")}>Более ранние недели</button>}
    </div>
    {busy && <p role="status">Обращаемся к меню аккаунта…</p>}
    {!busy && equal && <p role="status">План на экране совпадает с сохранённой копией аккаунта.</p>}
    {locked && <p role="status">Перед повторным сохранением откройте копию из аккаунта. Несохранённые изменения можно отменить только с подтверждением.</p>}
    {message && <p role="status">{message}</p>}
  </section>;
}
