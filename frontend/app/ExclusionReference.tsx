"use client";

import { useEffect, useState } from "react";
import { api } from "./api";
import { ExclusionEntry, findExclusions, readExclusionReference } from "./exclusion-reference";

type Snapshot = { revision: number; status: "loading" | "ready" | "error"; items: ExclusionEntry[] };
const PAGE_SIZE = 12;

export default function ExclusionReference() {
  const [view, setView] = useState({ open: false, revision: 0 });
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [query, setQuery] = useState("");
  const [visible, setVisible] = useState(PAGE_SIZE);
  const current = snapshot?.revision === view.revision ? snapshot : null;
  const items = current?.status === "ready" ? findExclusions(current.items, query) : [];

  useEffect(() => {
    if (!view.open) return;
    const controller = new AbortController();
    const revision = view.revision;
    setSnapshot({ revision, status: "loading", items: [] });
    api<unknown>("/api/v1/food-exclusions", { signal: controller.signal })
      .then((response) => {
        const reference = readExclusionReference(response);
        if (!controller.signal.aborted) setSnapshot({ revision, status: "ready", items: reference.items });
      })
      .catch(() => {
        if (!controller.signal.aborted) setSnapshot({ revision, status: "error", items: [] });
      });
    return () => controller.abort();
  }, [view.open, view.revision]);

  return <section id="food-exclusions" aria-labelledby="food-exclusions-title">
    <h2 id="food-exclusions-title">Пищевые исключения</h2>
    <p>Посмотрите, какие названия понимает проверка и какие продукты охватывает общий запрет. Вариант написания нужно перенести в форму или профиль самостоятельно.</p>
    <p className="nutrition-note" id="food-exclusions-limits">Это ограниченный словарь названий, а не полный список аллергенов или лечебных диет. Он не подтверждает состав упаковки, отсутствие скрытых компонентов и следов. Диагноз и название лекарства не заменяют конкретные пищевые исключения.</p>
    <details className="nutrition-details" open={view.open} onToggle={(event) => {
      if (event.target !== event.currentTarget) return;
      const open = event.currentTarget.open;
      setView((previous) => previous.open === open ? previous
        : { open, revision: open ? previous.revision + 1 : previous.revision });
      if (open) setVisible(PAGE_SIZE);
    }}>
      <summary>Посмотреть поддерживаемые названия</summary>
      {view.open && <div>
        {!current || current.status === "loading" ? <p role="status">Загружаем словарь…</p>
          : current.status === "error" ? <div className="error-box" role="alert">
            <p>Не удалось загрузить список. Его недоступность не означает, что исключений нет.</p>
            <button type="button" className="button button-outline" onClick={() => setView((previous) => ({ ...previous, revision: previous.revision + 1 }))}>Повторить загрузку словаря</button>
          </div> : <>
            <label className="field" htmlFor="food-exclusions-search"><span>Найти название исключения</span>
              <input id="food-exclusions-search" type="search" value={query} maxLength={100}
                aria-describedby="food-exclusions-limits food-exclusions-search-note"
                placeholder="Например, молоко или рыба" onChange={(event) => { setQuery(event.target.value); setVisible(PAGE_SIZE); }} />
            </label>
            <p id="food-exclusions-search-note"><small>Поиск выполняется на этой странице. Он не отправляет введённый текст на сервер и не меняет настройки профиля.</small></p>
            <p role="status" aria-live="polite">Найдено названий: {items.length}. Показано: {Math.min(visible, items.length)}.</p>
            {items.length ? <div className="profile-columns">{items.slice(0, visible).map((item) => <details className="profile-card nutrition-details" key={item.name}>
              <summary>{item.name}</summary>
              <p><strong>Варианты названия:</strong> {item.aliases.join(", ")}.</p>
              {item.also_excludes.length > 0 && <p><strong>Этот запрет также исключает:</strong> {item.also_excludes.join(", ")}.</p>}
            </details>)}</div> : <p>Такое название в словаре не найдено. Не заменяйте своё ограничение похожим словом без проверки смысла.</p>}
            {visible < items.length && <button type="button" className="button button-outline" onClick={() => setVisible((previous) => previous + PAGE_SIZE)}>Показать ещё названия</button>}
          </>}
      </div>}
    </details>
  </section>;
}
