"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "./api";

const COMMON = ["Сковорода на плите", "Кастрюля на плите", "Духовка", "Микроволновка", "Мультиварка", "Без нагрева"];
type Option = { name: string; category: string };

export default function CookingOptions({ selected, onChange }: { selected: string[]; onChange: (items: string[]) => void }) {
  const [query, setQuery] = useState("");
  const [catalog, setCatalog] = useState<Option[]>([]);
  const search = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const controller = new AbortController();
    api<Option[]>("/api/cooking/options", { signal: controller.signal }).then((values) => {
      if (!controller.signal.aborted) setCatalog(values);
    }).catch(() => {});
    return () => controller.abort();
  }, []);
  const additions = selected.filter((item) => !COMMON.includes(item));
  const normalized = query.trim().replace(/\s+/g, " ");
  const lookup = normalized.toLocaleLowerCase("ru");
  const isDuplicate = selected.some((item) => item.toLocaleLowerCase("ru") === normalized.toLocaleLowerCase("ru"));
  const filtered = lookup ? catalog.filter((item) => !COMMON.includes(item.name) && !selected.includes(item.name)
    && (item.name + " " + item.category).toLocaleLowerCase("ru").includes(lookup)).slice(0, 8) : [];
  function toggle(item: string) {
    if (selected.includes(item)) onChange(selected.filter((value) => value !== item));
    else if (selected.length < 12) onChange([...selected, item]);
  }
  function finishAdd() {
    setQuery("");
    search.current?.focus();
  }
  function addCustom() {
    if (!normalized || normalized.length > 80 || isDuplicate || selected.length >= 12) return;
    const option = [...COMMON, ...catalog.map((item) => item.name)].find((item) => item.toLocaleLowerCase("ru") === normalized.toLocaleLowerCase("ru")) ?? normalized;
    onChange([...selected, option]); finishAdd();
  }
  function option(item: string, fromSearch = false) {
    const checked = selected.includes(item);
    return <label className={checked ? "equipment-choice selected" : "equipment-choice"} key={item}>
      <input type="checkbox" checked={checked} disabled={!checked && selected.length >= 12}
        onChange={() => { toggle(item); if (fromSearch) finishAdd(); }} />
      <span>{checked && <span aria-hidden="true">✓ </span>}{item}</span>
    </label>;
  }
  return <fieldset className="equipment-field">
    <legend>Посуда и способ приготовления</legend>
    <div className="equipment-list">{COMMON.map((item) => option(item))}{additions.map((item) => option(item))}</div>
    <div className="field edition-equipment-search">
      <label htmlFor="cooking-option-search">Найти посуду или добавить свою</label>
      <div className="equipment-custom-row">
        <input ref={search} id="cooking-option-search" type="search" value={query} maxLength={80}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); if (!event.nativeEvent.isComposing) addCustom(); } }}
          placeholder="Например: коврик или казан" />
        <button type="button" className="button button-outline" disabled={!normalized || isDuplicate || selected.length >= 12} onClick={addCustom}>Добавить</button>
      </div>
    </div>
    {!!filtered.length && <div className="equipment-list" role="group" aria-label="Найденная посуда">{filtered.map((item) => option(item.name, true))}</div>}
  </fieldset>;
}
