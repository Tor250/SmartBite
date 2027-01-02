"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { recipeOwner, type HistoryItem } from "./recipe-library";
import { shoppingStock } from "./shopping-list";
import { loadMenuBook, type MenuBook } from "./menu-book";
import { savedWeeks, weekForDate, type WeekArchive } from "./week-archive";
import { remainingStock, pantryChoices, planThree, groceries, monday, place, readWeek, shift, slotLabel, usable, type Entry } from "./week-menu";
import RecipeIngredients from "./RecipeIngredients";
import WeekAccount from "./WeekAccount";

type Props = { token: string; onOpen: (item: HistoryItem) => void };
type BookSnapshot = { token: string; search: string; revision: number;
  state: "loading" | "ready" | "error"; data: MenuBook | null; error: string; scanned: number; total: number };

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
    {open !== null && <div hidden={!open}><Planner {...props} active={!!open} key={props.token} /></div>}
  </section>;
}

export function Planner({ token, active = true, onOpen }: Props & { active?: boolean }) {
  const [week, setWeek] = useState(() => monday(new Date()));
  const [rows, setRows] = useState<Entry[]>([]);
  const [books, setBooks] = useState(new Map<number, HistoryItem>());
  const [loading, setLoading] = useState(true);
  const [key, setKey] = useState("");
  const [keyOwner, setKeyOwner] = useState("");
  const [weekDate, setWeekDate] = useState(week);
  const [archiveRevision, setArchiveRevision] = useState(0);
  const [archive, setArchive] = useState<{ token: string; key: string; data: WeekArchive | null; error: string } | null>(null);
  const [note, setNote] = useState("");
  const [dirty, setDirty] = useState(false);
  const [reload, setReload] = useState(0);
  const [slot, setSlot] = useState(0);
  const [selected, setSelected] = useState("");
  const [batches, setBatches] = useState(1);
  const [pantry, setPantry] = useState<string[]>([]);
  const [shoppingSeed, setShoppingSeed] = useState<Record<number, string>>({});
  const [amounts, setAmounts] = useState(new Map<string, string>());
  const [skipped, setSkipped] = useState<number[]>([]);
  const original = useRef<string | null>(null);
  const restored = useRef<{ token: string; week: string; rows: Entry[]; omitted: number } | null>(null);
  const [bookSearch, setBookSearch] = useState("");
  const [bookQuery, setBookQuery] = useState("");
  const [bookRevision, setBookRevision] = useState(0);
  const [bookSnapshot, setBookSnapshot] = useState<BookSnapshot | null>(null);
  const bookIdentity = useRef({ token, search: bookQuery, revision: bookRevision });
  bookIdentity.current = { token, search: bookQuery, revision: bookRevision };
  const currentBook = bookSnapshot?.token === token && bookSnapshot.search === bookQuery
    && bookSnapshot.revision === bookRevision ? bookSnapshot : null;
  const currentArchive = keyOwner === token && archive?.token === token && archive.key === key ? archive : null;

  useEffect(() => {
    if (!key || keyOwner !== token || !sameSession(token)) return;
    const update = () => {
      if (!sameSession(token)) return;
      try { setArchive({ token, key, data: savedWeeks(localStorage, key), error: "" }); }
      catch { setArchive({ token, key, data: null, error: "Не удалось прочитать список сохранённых недель." }); }
    };
    update();
    const changed = (event: StorageEvent) => {
      if (!sameSession(token) || (event.storageArea && event.storageArea !== localStorage)) return;
      if (event.key !== null && !event.key.startsWith(key)) return;
      update();
      if (event.key === null || event.key === key + week) {
        setNote("Сохранённая неделя изменилась в другой вкладке. Нажмите «Обновить», прежде чем сохранять план.");
      }
    };
    window.addEventListener("storage", changed);
    return () => window.removeEventListener("storage", changed);
  }, [token, key, keyOwner, week, archiveRevision]);

  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    const identity = { token, search: bookQuery, revision: bookRevision };
    let disposed = false;
    let timedOut = false;
    const current = () => !disposed && sameSession(token)
      && bookIdentity.current.token === token && bookIdentity.current.search === bookQuery
      && bookIdentity.current.revision === bookRevision;
    setBookSnapshot({ ...identity, state: "loading", data: null, error: "", scanned: 0, total: 0 });
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, 20000);
    loadMenuBook((path, signal) => api(path, { signal }, token), controller.signal, bookQuery,
      (scanned, total) => { if (current()) setBookSnapshot({ ...identity,
        state: "loading", data: null, error: "", scanned, total }); })
      .then(data => { if (current()) setBookSnapshot({ ...identity,
        state: "ready", data, error: "", scanned: data.scanned, total: data.total }); })
      .catch(() => { if (current()) setBookSnapshot({ ...identity, state: "error", data: null,
        error: timedOut ? "Книга загружается слишком долго. Попробуйте обновить список."
          : "Не удалось загрузить книгу для меню. Проверьте соединение и попробуйте ещё раз.",
        scanned: 0, total: 0 }); })
      .finally(() => clearTimeout(timer));
    return () => { disposed = true; clearTimeout(timer); controller.abort(); };
  }, [token, active, bookQuery, bookRevision]);

  useEffect(() => {
    const controller = new AbortController();
    const current = () => !controller.signal.aborted && sameSession(token);
    async function read() {
      let storage = "", raw: string | null = null;
      try { storage = await deviceKey(token); raw = localStorage.getItem(storage + week); }
      catch { storage = ""; }
      if (!current()) return;
      const supplied = restored.current?.token === token && restored.current.week === week ? restored.current : null;
      const plan = supplied?.rows ?? readWeek(raw);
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
      restored.current = null;
      setKey(storage); setKeyOwner(token); setRows(plan); setBooks(available); setLoading(false);
      if (supplied) {
        setDirty(true);
        setNote("Открыта копия аккаунта." + (supplied.omitted ? " Удалённые рецепты не перенесены: " + supplied.omitted + "." : ""));
      } else if (!storage) setNote("Хранилище устройства недоступно. Можно использовать копию аккаунта.");
    }
    read().catch(() => {
      if (!controller.signal.aborted) {
        setLoading(false);
        setNote("Сохранённое меню не удалось открыть. Доступен временный план.");
      }
    });
    return () => controller.abort();
  }, [week, token, reload]);

  const options = currentBook?.state === "ready" ? currentBook.data?.items ?? [] : [];
  const availableKeys = pantryChoices(options);
  const chosen = pantry.filter(key => availableKeys.some(([name]) => name === key));
  const { free, error: stockError } = remainingStock(chosen, amounts, rows, books);
  const preview = !stockError && chosen.length
    ? planThree(slot, rows, books, options.filter(r => !skipped.includes(r.id)), chosen, free) : [];
  const picked = options.find(r => String(r.id) === selected);
  const occupied = rows.some(row => row.slot === slot);
  const list = groceries(rows, books);
  const slots = Array.from({ length: 21 }, (_, i) => i);

  function change(plan: Entry[], seed: Record<number, string> = {}) {
    setShoppingSeed(seed);
    setRows(plan); setDirty(true); setNote("");
  }

  function save() {
    if (!sameSession(token) || !key || keyOwner !== token) return;
    try {
      if (localStorage.getItem(key + week) !== original.current) {
        setNote("План изменён в другой вкладке. Здесь он не перезаписан.");
        return;
      }
      const raw = rows.length ? JSON.stringify(rows) : null;
      if (raw) localStorage.setItem(key + week, raw);
      else localStorage.removeItem(key + week);
      original.current = raw;
      setArchiveRevision(v => v + 1);
      setDirty(false); setNote(rows.length ? "Меню сохранено на устройстве." : "Неделя очищена.");
    } catch { setNote("Не удалось сохранить. План остался открытым."); }
  }

  function loadWeek(date: string, supplied?: { rows: Entry[]; omitted: number }) {
    if (weekForDate(date) !== date || !sameSession(token)) return;
    if (dirty && !window.confirm("Отменить несохранённые изменения меню?")) return;
    restored.current = supplied ? { token, week: date, ...supplied } : null;
    setShoppingSeed({});
    setLoading(true); setKey(""); setKeyOwner(""); setWeek(date); setWeekDate(date); setRows([]); setBooks(new Map());
    setPantry([]); setSkipped([]); setAmounts(new Map());
    setSelected(""); setSlot(0); setBatches(1); setDirty(false); setNote(""); setReload(v => v + 1);
  }

  function copyNext() {
    if (!key || keyOwner !== token || !sameSession(token)) return;
    try {
      const next = shift(week, 7);
      if (localStorage.getItem(key + next) !== null) {
        setNote("Следующая неделя уже запланирована. Копирование отменено.");
        return;
      }
      localStorage.setItem(key + next, JSON.stringify(rows.map(row => ({ ...row, done: false }))));
      setArchiveRevision(v => v + 1);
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
    <div className="week-row">
      <label className="field">Сохранённые недели
        <select value={currentArchive?.data?.weeks.some(item => item.week === week) ? week : ""}
          disabled={!currentArchive?.data?.weeks.length} onChange={event => loadWeek(event.currentTarget.value)}>
          <option value="">Выберите неделю</option>
          {currentArchive?.data?.weeks.map(item => <option key={item.week} value={item.week}>
            {item.week} — {shift(item.week, 6)} · блюд: {item.dishes}
          </option>)}
        </select>
      </label>
      <label className="field">Любой день нужной недели
        <input type="date" value={weekDate} onChange={event => setWeekDate(event.currentTarget.value)} />
      </label>
      <button className="button button-outline" type="button" onClick={() => {
        const target = weekForDate(weekDate);
        if (target) loadWeek(target); else setNote("Выберите существующую дату.");
      }}>Открыть неделю</button>
      <button className="text-button" type="button" onClick={() => loadWeek(monday(new Date()))}>Текущая неделя</button>
    </div>
    {currentArchive?.error && <p role="status">{currentArchive.error}</p>}
    {currentArchive?.data && !currentArchive.data.weeks.length && <small>На устройстве пока нет сохранённых непустых недель.</small>}
    {!!currentArchive?.data?.invalid && <small>Не удалось прочитать планов: {currentArchive.data.invalid}. Данные на устройстве сохранены.</small>}
    {currentArchive?.data?.truncated && <small>Список недель показан не полностью. Откройте более раннюю неделю по дате.</small>}
    <p>Выберите блюдо из своей книги. Поиск и фильтры основного списка не меняют варианты для меню.</p>
    <form className="week-row" role="search" aria-label="Поиск рецептов для меню" onSubmit={event => {
      event.preventDefault();
      if (!sameSession(token)) return;
      setBookQuery(bookSearch.trim()); setBookRevision(v => v + 1); setSelected("");
    }}>
      <label className="field">Найти в книге для меню
        <input type="search" value={bookSearch} maxLength={100} placeholder="Название или ингредиент"
          onChange={event => setBookSearch(event.currentTarget.value)} />
      </label>
      <button className="button button-outline" type="submit">Найти</button>
      <button className="text-button" type="button" onClick={() => {
        if (!sameSession(token)) return;
        setBookSearch(""); setBookQuery(""); setSelected(""); setBookRevision(v => v + 1);
      }}>{bookQuery ? "Вся книга" : "Обновить книгу"}</button>
    </form>
    {(!currentBook || currentBook.state === "loading") && <p role="status">Загружаем книгу для меню…
      {!!currentBook?.total && ` ${currentBook.scanned} из ${currentBook.total}`}</p>}
    {currentBook?.state === "error" && <p role="alert">{currentBook.error}</p>}
    {currentBook?.state === "ready" && <p role="status">Доступно для меню: {options.length}.
      {!currentBook.data?.complete && ` Загружены первые ${currentBook.scanned} из ${currentBook.total} записей. Уточните поиск, чтобы найти остальные.`}
      {currentBook.data?.complete && currentBook.total > options.length && " Недоступные записи не предлагаются."}
      {currentBook.data?.complete && !options.length && (bookQuery ? " По этому запросу нет доступных блюд." : " Сначала сохраните рецепт в избранное.")}
    </p>}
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
    <details className="week-ideas">
      <summary>Придумать меню на три дня</summary>
      <p>Начнём с выбранного дня и предложим по одному блюду на этот же приём пищи до конца недели.
        Выберите продукты из загруженных рецептов книги. При желании укажите количество, которое есть дома.
        Для большой книги подбор приблизительный: можно заменить любое предложенное блюдо.</p>
      <div className="week-row">
        <label className="field">Первый день и приём пищи
          <select value={slot} onChange={event => setSlot(Number(event.target.value))}>
            {slots.map(i => <option key={i} value={i}>{slotLabel(week, i)}</option>)}
          </select>
        </label>
        <label className="field">Использовать в первую очередь
          <select value="" onChange={e => {
            const key = e.currentTarget.value;
            if (key && !chosen.includes(key)) setPantry([...chosen, key]);
          }}>
            <option value="">Выберите продукт</option>
            {availableKeys.map(([key, label]) => <option key={key} value={key} disabled={chosen.includes(key)}>{label}</option>)}
          </select>
        </label>
      </div>
      {chosen.length > 0 && <small>Без количества учитываем только название. Из указанного запаса сначала вычитаем
        блюда этой недели, которые ещё не приготовлены. Остальные продукты проверьте по списку покупок.</small>}
      {chosen.map(key => <div key={key} className="week-row">
        <label className="field">{key} · есть дома
          <input type="text" maxLength={24} placeholder="Например, 250 г, 1 л или 3 шт."
            value={amounts.get(key) ?? ""}
            onChange={event => setAmounts(new Map(amounts).set(key, event.currentTarget.value))} />
        </label>
        <button type="button" className="button button-outline" aria-label={"Исключить из приоритета: " + key} onClick={() => {
          const next = new Map(amounts);
          next.delete(key);
          setAmounts(next); setPantry(chosen.filter(k => k !== key));
        }}>Убрать</button>
      </div>)}
      {stockError && <p role="status">{stockError}</p>}
      {!stockError && chosen.length > 0 && !preview.length && <p role="status">Нет новых совпадений на свободные дни. Проверьте запас, дату и единицы в рецептах.</p>}
      {free.size > 0 && !stockError && <small>Пропускаем варианты, если запаса не хватит или неясно,
        сколько уйдёт. Учитываем продукты с одинаковым названием. При добавлении меню учтём запас в покупках. После обновления страницы количества сбросятся.</small>}
      {preview.map(({ entry, dish, hits, other, balances }) => <div key={entry.slot} className="week-entry">
        <strong>{slotLabel(week, entry.slot)}</strong>
        <span>{dish.title}</span>
        <small>Подходит: {hits.join(", ")} · ещё продуктов: {other}</small>
        {balances.map(line => <small key={line}>{line}</small>)}
        <button type="button" className="text-button" aria-label={"Пропустить: " + dish.title}
          onClick={() => setSkipped([...skipped, dish.id])}>Пропустить</button>
      </div>)}
      <div className="week-row">
        {preview.length > 0 && <button className="button button-primary" type="button" onClick={() => {
          if (!sameSession(token) || preview.some(p => rows.some(r => r.slot === p.entry.slot))) return;
          const next = new Map(books);
          let plan = rows;
          for (const { entry, dish } of preview) {
            next.set(dish.id, dish);
            plan = place(plan, entry);
          }
          // Список включает старые и новые блюда, поэтому переносим весь исходный запас.
          const originalStock = remainingStock(chosen, amounts, [], new Map()).free;
          const seed = shoppingStock(groceries(plan, next).items, originalStock);
          setBooks(next); change(plan, seed); setPantry([]); setSkipped([]); setAmounts(new Map());
          setNote("Добавлено блюд: " + preview.length + ". Проверьте покупки и сохраните план.");
        }}>Включить в меню · {preview.length}</button>}
        {skipped.length > 0 && <button className="text-button" type="button" onClick={() => setSkipped([])}>Вернуть пропущенные</button>}
      </div>
    </details>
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
    <small>Кнопка «Сохранить на устройстве» хранит план в этом браузере. Для других устройств сохраните копию в аккаунте. {dirty && "Сейчас есть несохранённые изменения на устройстве."}</small>
    <span role="status">{note}</span>
    <WeekAccount key={token + week} token={token} week={week} rows={rows} active={active}
      onRestore={(date, plan, omitted) => loadWeek(date, { rows: plan, omitted })} />
    {rows.length > 0 && <div>
      <h3>Покупки на неделю</h3>
      <p>Без уже приготовленных блюд. {Object.keys(shoppingSeed).length
        ? "При добавлении меню учли ваш запас. Проверьте количества в списке. После изменения плана их нужно будет указать заново."
        : "Отметьте запасы вручную."}</p>
      {list.unavailable > 0 && <p role="status">Неполный список: пропущено недоступных блюд — {list.unavailable}.</p>}
      {list.items.length ? <RecipeIngredients key={JSON.stringify([week, list.items, shoppingSeed])} initialStock={shoppingSeed} ingredients={list.items} incomplete={list.unavailable > 0} /> :
        !list.unavailable && <p>Все блюда приготовлены.</p>}
    </div>}
  </div>;
}
