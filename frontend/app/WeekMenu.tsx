"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { recipeOwner, type HistoryItem } from "./recipe-library";
import { groceries, monday, place, readWeek, shift, slotLabel, usable, type Entry } from "./week-menu";
import RecipeIngredients from "./RecipeIngredients";

type Props = { token: string; choices: HistoryItem[]; onOpen: (item: HistoryItem) => void };

function sameSession(token: string) {
  try { return sessionStorage.getItem("smartbite-token") === token; } catch { return false; }
}

async function deviceKey(token: string) {
  if (!sameSession(token)) throw Error();
  const owner = recipeOwner(sessionStorage.getItem("smartbite-email") || "");
  if (!owner) throw Error();
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode("smartbite-week:" + owner));
  return "smartbite-week-v1:" + Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("") + ":";
}

export default function WeekMenu(props: Props) {
  const [open, setOpen] = useState<boolean | null>(null);
  return <section className="week" aria-label="Меню на неделю">
    <button className="button button-outline" type="button" aria-expanded={!!open} onClick={() => setOpen(!open)}>
      {open ? "Свернуть меню на неделю" : "Меню на неделю"}
    </button>
    {open !== null && <div hidden={!open}><Planner {...props} key={props.token} /></div>}
  </section>;
}

function Planner({ token, choices, onOpen }: Props) {
  const [week, setWeek] = useState(() => monday(new Date()));
  const [rows, setRows] = useState<Entry[]>([]);
  const [books, setBooks] = useState(new Map<number, HistoryItem>());
  const [loading, setLoading] = useState(true);
  const [key, setKey] = useState("");
  const [note, setNote] = useState("");
  const [dirty, setDirty] = useState(false);
  const [reload, setReload] = useState(0);
  const [slot, setSlot] = useState(0);
  const [selected, setSelected] = useState("");
  const [batches, setBatches] = useState(1);
  const original = useRef<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const current = () => !controller.signal.aborted && sameSession(token);
    async function read() {
      const storage = await deviceKey(token);
      if (!current()) return;
      const raw = localStorage.getItem(storage + week);
      const plan = readWeek(raw);
      if (!plan) throw Error();
      const available = new Map<number, HistoryItem>();
      for (const id of new Set(plan.map(row => row.id))) {
        if (!current()) return;
        try {
          const item = await api<HistoryItem>("/api/recipes/" + id, { signal: controller.signal }, token);
          if (usable(item) && item.id === id) available.set(id, item);
        } catch { /* Недоступная запись остаётся в календаре без старого состава. */ }
      }
      if (!current()) return;
      original.current = raw;
      setKey(storage); setRows(plan); setBooks(available); setLoading(false);
    }
    read().catch(() => {
      if (!controller.signal.aborted) {
        setLoading(false);
        setNote("Сохранённое меню не удалось открыть. Доступен временный план.");
      }
    });
    return () => controller.abort();
  }, [week, token, reload]);

  const options = choices.filter(usable);
  const picked = options.find(r => String(r.id) === selected);
  const occupied = rows.some(row => row.slot === slot);
  const list = groceries(rows, books);
  const slots = Array.from({ length: 21 }, (_, i) => i);

  function change(plan: Entry[]) {
    setRows(plan); setDirty(true); setNote("");
  }

  function save() {
    if (!sameSession(token) || !key) return;
    try {
      if (localStorage.getItem(key + week) !== original.current) {
        setNote("План изменён в другой вкладке. Здесь он не перезаписан.");
        return;
      }
      const raw = rows.length ? JSON.stringify(rows) : null;
      if (raw) localStorage.setItem(key + week, raw);
      else localStorage.removeItem(key + week);
      original.current = raw;
      setDirty(false); setNote(rows.length ? "Меню сохранено на устройстве." : "Неделя очищена.");
    } catch { setNote("Не удалось сохранить. План остался открытым."); }
  }

  function loadWeek(date: string) {
    if (dirty && !window.confirm("Отменить несохранённые изменения меню?")) return;
    setLoading(true); setKey(""); setWeek(date); setRows([]); setBooks(new Map());
    setSelected(""); setSlot(0); setBatches(1); setDirty(false); setNote(""); setReload(v => v + 1);
  }

  function copyNext() {
    if (!key || !sameSession(token)) return;
    try {
      const next = shift(week, 7);
      if (localStorage.getItem(key + next) !== null) {
        setNote("Следующая неделя уже запланирована. Копирование отменено.");
        return;
      }
      localStorage.setItem(key + next, JSON.stringify(rows.map(row => ({ ...row, done: false }))));
      setNote("Скопировано на следующую неделю без отметок о готовке.");
    } catch { setNote("Не удалось скопировать неделю."); }
  }

  if (loading) return <p role="status">Открываем меню…</p>;
  return <div className="week-content">
    <div className="week-row">
      <button type="button" className="text-button" onClick={() => loadWeek(shift(week, -7))}>← Предыдущая</button>
      <strong>{week} — {shift(week, 6)}</strong>
      <button type="button" className="text-button" onClick={() => loadWeek(shift(week, 7))}>Следующая →</button>
    </div>
    <p>Выберите блюдо с текущей страницы избранного. Для других блюд используйте поиск ниже.</p>
    <div className="week-row">
      <label className="field">День и приём пищи
        <select value={slot} onChange={event => setSlot(Number(event.target.value))}>
          {slots.map(i => <option key={i} value={i}>{slotLabel(week, i)}{rows.some(r => r.slot === i) && " · занято"}</option>)}
        </select>
      </label>
      <label className="field">Из избранного
        <select value={picked ? selected : ""} onChange={event => setSelected(event.target.value)}>
          <option value="">Выберите рецепт</option>
          {options.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>
      </label>
      <label className="field">Количество
        <select value={batches} onChange={event => setBatches(Number(event.target.value))}>
          {slots.slice(0, 10).map(i => <option key={i} value={i + 1}>× {i + 1} по рецепту</option>)}
        </select>
      </label>
      <button className="button button-primary" type="button" disabled={!picked} onClick={() => {
        if (!picked || !sameSession(token)) return;
        setBooks(new Map(books).set(picked.id, picked));
        const next = place(rows, { slot, id: picked.id, batches, done: false });
        change(next);
        setSlot(slots.find(i => !next.some(r => r.slot === i)) ?? slot);
      }}>{occupied ? "Заменить блюдо" : "Добавить"}</button>
    </div>
    {picked && rows.some(r => r.id === picked.id && r.slot !== slot) &&
      <small>Это блюдо уже есть на неделе. Можно повторить или выбрать другое.</small>}
    {rows.map(row => {
      const item = books.get(row.id);
      const label = slotLabel(week, row.slot);
      return <div key={row.slot} className="week-entry">
        <strong>{label}</strong>
        {item ? <button className="text-button" type="button" onClick={() => {
          if (!dirty || window.confirm("Открыть рецепт без сохранения изменений в меню?")) onOpen(item);
        }}>{item.title} × {row.batches}</button> : <span>Рецепт недоступен</span>}
        <label><input type="checkbox" checked={row.done} aria-label={"Приготовлено: " + label}
          onChange={() => change(place(rows, { ...row, done: !row.done }))} /> Приготовлено</label>
        <select aria-label={"Перенести: " + label} value={row.slot} onChange={event => {
          change(place(rows, { ...row, slot: Number(event.target.value) }, row.slot));
        }}>
          {slots.map(i => <option key={i} value={i} disabled={i !== row.slot && rows.some(r => r.slot === i)}>
            {i === row.slot ? "Перенести…" : slotLabel(week, i)}
          </option>)}
        </select>
        <button className="text-button" type="button" aria-label={"Убрать: " + label}
          onClick={() => change(rows.filter(entry => entry.slot !== row.slot))}>Убрать</button>
      </div>;
    })}
    <div className="week-row">
      {!!key && <button className="button button-outline" disabled={!dirty} type="button" onClick={save}>
        {rows.length ? "Сохранить на устройстве" : "Сохранить пустую неделю"}
      </button>}
      {!!key && !!rows.length && !dirty && <button className="text-button" type="button" onClick={copyNext}>Скопировать на следующую неделю</button>}
      <button className="text-button" type="button" onClick={() => loadWeek(week)}>Обновить</button>
    </div>
    <small>План хранится только в этом браузере после сохранения. {dirty && "Сейчас есть несохранённые изменения."}</small>
    <span role="status">{note}</span>
    {rows.length > 0 && <div>
      <h3>Покупки на неделю</h3>
      <p>Без уже приготовленных блюд. Отметьте запасы вручную.</p>
      {list.unavailable > 0 && <p role="status">Неполный список: пропущено недоступных блюд — {list.unavailable}.</p>}
      {list.items.length ? <RecipeIngredients key={JSON.stringify([week, list.items])} ingredients={list.items} incomplete={list.unavailable > 0} /> :
        !list.unavailable && <p>Все блюда приготовлены.</p>}
    </div>}
  </div>;
}
