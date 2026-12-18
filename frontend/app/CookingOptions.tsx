"use client";

import { useEffect, useState } from "react";
import { api } from "./api";

const COMMON = ["Сковорода на плите", "Кастрюля на плите", "Духовка", "Микроволновка", "Мультиварка", "Без нагрева"];
type Option = { name: string; category: string };

export default function CookingOptions({ selected, onChange }: { selected: string[]; onChange: (items: string[]) => void }) {
  const [expanded, setExpanded] = useState(false);
  const [custom, setCustom] = useState("");
  const [query, setQuery] = useState("");
  const [catalog, setCatalog] = useState<Option[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    api<Option[]>("/api/cooking/options", { signal: controller.signal }).then(setCatalog).catch(() => {});
    return () => controller.abort();
  }, []);
  const additions = selected.filter((item) => !COMMON.includes(item));
  const normalized = custom.trim().replace(/\s+/g, " ");
  const isDuplicate = selected.some((item) => item.toLocaleLowerCase("ru") === normalized.toLocaleLowerCase("ru"));
  const filtered = catalog.filter((item) => !selected.includes(item.name) && (item.name + " " + item.category).toLocaleLowerCase("ru").includes(query.trim().toLocaleLowerCase("ru")));
  function toggle(item: string) { onChange(selected.includes(item) ? selected.filter((value) => value !== item) : [...selected, item]); }
  function addCustom() {
    if (!normalized || normalized.length > 80 || isDuplicate || selected.length >= 12) return;
    const option = [...COMMON, ...catalog.map((item) => item.name)].find((item) => item.toLocaleLowerCase("ru") === normalized.toLocaleLowerCase("ru")) ?? normalized;
    onChange([...selected, option]); setCustom("");
  }
  function option(item: string) {
    const checked = selected.includes(item);
    return <label className={checked ? "equipment-choice selected" : "equipment-choice"} key={item}><input type="checkbox" checked={checked} disabled={!checked && selected.length >= 12} onChange={() => toggle(item)} /><span className="checkmark" aria-hidden="true">✓</span>{item}</label>;
  }
  return <fieldset className="equipment-field"><legend>Как хотите готовить сейчас?</legend><p>Выберите подходящий способ и, если нужно, посуду. Использовать всё сразу не требуется. Без выбора предложим способ сами.</p>
    <div className="equipment-list">{COMMON.map(option)}{additions.map(option)}<button type="button" className="equipment-more" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{expanded ? "− Скрыть" : "+ Другой вариант"}</button></div>
    {expanded && <div className="equipment-picker"><label className="field"><span>Найти посуду или технику</span><input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Например: коврик, форма, противень" /></label>
      <div className="equipment-catalog">{[...new Set(filtered.map((item) => item.category))].map((category) => <section key={category}><h3>{category}</h3><div className="equipment-list">{filtered.filter((item) => item.category === category).map((item) => option(item.name))}</div></section>)}{!filtered.length && <p>Подходящего варианта нет в списке. Добавьте свой ниже.</p>}</div>
      <div className="field equipment-custom"><label htmlFor="custom-cooking-option">Свой вариант</label><div className="equipment-custom-row"><input id="custom-cooking-option" value={custom} maxLength={80} onChange={(event) => setCustom(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); addCustom(); } }} placeholder="Например: овальная форма 28 см" /><button type="button" className="button button-outline" disabled={!normalized || isDuplicate || selected.length >= 12} onClick={addCustom}>Добавить</button></div></div>
    </div>}
  </fieldset>;
}
