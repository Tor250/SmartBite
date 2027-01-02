"use client";

import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { readExclusionPreview, type ExclusionPreviewData } from "./exclusion-preview";

type Props = { values: string[]; scope: string; disabled?: boolean };
type Snapshot = { key: string; revision: number; status: "loading" | "ready" | "error"; data: ExclusionPreviewData | null; message?: string };
const PAGE = 12;

export default function ExclusionPreview({ values, scope, disabled = false }: Props) {
  const key = JSON.stringify([scope, values]);
  const identity = useRef({ key, disabled });
  identity.current = { key, disabled };
  const running = useRef<{ key: string; revision: number } | null>(null);
  const sequence = useRef(0);
  const [request, setRequest] = useState<{ key: string; values: string[]; revision: number } | null>(null);
  const [open, setOpen] = useState(false);
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [visible, setVisible] = useState(PAGE);
  const [unknownVisible, setUnknownVisible] = useState(PAGE);
  const current = !disabled && request?.key === key && snapshot?.key === key
    && request.revision === snapshot.revision ? snapshot : null;
  const loading = open && !disabled && request?.key === key && (!current || current.status === "loading");

  useEffect(() => {
    if (request && (request.key !== key || disabled)) {
      setRequest(null); setSnapshot(null);
      return;
    }
    if (!open || disabled || !request || request.key !== key) return;
    const controller = new AbortController();
    const selected = request;
    const live = () => !controller.signal.aborted && identity.current.key === selected.key && !identity.current.disabled;
    setSnapshot({ key, revision: selected.revision, status: "loading", data: null });
    api<unknown>("/api/v1/food-exclusions/preview", { method: "POST", signal: controller.signal,
      body: JSON.stringify({ exclusions: selected.values }) })
      .then(value => {
        const data = readExclusionPreview(value);
        if (live()) setSnapshot({ key, revision: selected.revision, status: "ready", data });
      })
      .catch(error => { if (live()) setSnapshot({ key, revision: selected.revision, status: "error", data: null,
        message: error instanceof ApiError && error.status === 422
          ? "Сократите список: до 90 пунктов по 1000 символов и до 10000 символов всего. Исходные поля сохранены."
          : "Разбор временно недоступен. Поля сохранены; попробуйте обновить разбор." }); })
      .finally(() => { if (running.current?.revision === selected.revision) running.current = null; });
    return () => { controller.abort(); if (running.current?.revision === selected.revision) running.current = null; };
  }, [request, key, open, disabled]);

  function begin() {
    if (disabled || running.current?.key === key) return;
    const revision = ++sequence.current;
    running.current = { key, revision };
    setVisible(PAGE); setUnknownVisible(PAGE); setOpen(true);
    setRequest({ key, values: [...values], revision });
  }

  return <section className="exclusion-preview" aria-label="Разбор пищевых исключений">
    <div className="recipe-actions">
      <button type="button" className="text-button" disabled={disabled || loading} onClick={begin}>
        {loading ? "Разбираем исключения…" : open ? "Обновить разбор" : "Показать разбор исключений"}
      </button>
      {open && <button type="button" className="text-button" onClick={() => {
        running.current = null; setOpen(false); setRequest(null); setSnapshot(null);
      }}>Скрыть разбор</button>}
    </div>
    {open && !disabled && <div>
      {!current && !loading && <p role="status">Исключения изменились. Обновите разбор.</p>}
      {loading && <p role="status">Разбираем указанные названия…</p>}
      {current?.status === "error" && <p role="alert">{current.message}</p>}
      {current?.status === "ready" && current.data && <>
        {current.data.status === "empty" ? <p role="status">В этом списке пищевые исключения не указаны.</p> : <>
          {current.data.status === "incomplete" && <div>
            <p role="alert">Разбор неполный. Уточните нераспознанные пункты в исходном поле.</p>
            <p>Не распознано: {current.data.unknown.length}. Показано: {Math.min(unknownVisible, current.data.unknown.length)}.</p>
            <ul>{current.data.unknown.slice(0, unknownVisible).map(value => <li key={value}>{value}</li>)}</ul>
            {unknownVisible < current.data.unknown.length && <button type="button" className="text-button"
              onClick={() => setUnknownVisible(count => count + PAGE)}>Показать ещё нераспознанные пункты</button>}
          </div>}
          <p role="status">Распознано названий: {current.data.items.length}. С учётом групп исключается названий: {current.data.total_excluded}. Показано: {Math.min(visible, current.data.items.length)}.</p>
          {current.data.items.slice(0, visible).map(item => <details className="nutrition-details" key={item.name}>
            <summary>{item.name}</summary>
            <p>{item.also_excludes.length ? "Также исключаются: " + item.also_excludes.join(", ") + "."
              : "Это название и его проверенные формы."}</p>
          </details>)}
          {visible < current.data.items.length && <button type="button" className="text-button"
            onClick={() => setVisible(count => count + PAGE)}>Показать ещё распознанные названия</button>}
        </>}
        <p><small>Показан разбор названий. Проверка самого рецепта выполняется отдельно при подборе и открытии.</small></p>
      </>}
    </div>}
  </section>;
}
