"use client";

import { useState } from "react";

const COMMON = ["Сковорода на плите", "Кастрюля на плите", "Духовка", "Микроволновка", "Мультиварка", "Без нагрева"];
const EXTRA = ["Аэрогриль", "Блендер", "Пароварка", "Рисоварка", "Вафельница", "Сэндвичница", "Тостер", "Чайник", "Йогуртница", "Мясорубка"];

export default function CookingOptions({ selected, onChange }: { selected: string[]; onChange: (items: string[]) => void }) {
  const [expanded, setExpanded] = useState(false);
  const [custom, setCustom] = useState("");
  const customOptions = selected.filter((item) => !COMMON.includes(item) && !EXTRA.includes(item));
  const normalized = custom.trim().replace(/\s+/g, " ");
  const isDuplicate = selected.some((item) => item.toLocaleLowerCase("ru") === normalized.toLocaleLowerCase("ru"));

  function toggle(item: string) {
    onChange(selected.includes(item) ? selected.filter((value) => value !== item) : [...selected, item]);
  }

  function addCustom() {
    if (!normalized || normalized.length > 80 || isDuplicate || selected.length >= 12) return;
    const option = [...COMMON, ...EXTRA].find((item) => item.toLocaleLowerCase("ru") === normalized.toLocaleLowerCase("ru")) ?? normalized;
    onChange([...selected, option]);
    setCustom("");
  }

  function option(item: string) {
    const checked = selected.includes(item);
    return <label className={checked ? "equipment-choice selected" : "equipment-choice"} key={item}>
      <input type="checkbox" checked={checked} disabled={!checked && selected.length >= 12} onChange={() => toggle(item)} />
      <span className="checkmark" aria-hidden="true">✓</span>{item}
    </label>;
  }

  return <fieldset className="equipment-field">
    <legend>Как хотите готовить сейчас?</legend>
    <p>Выберите один или несколько подходящих вариантов. Использовать все сразу не нужно. Если не выбирать, предложим способ сами.</p>
    <div className="equipment-list">{COMMON.map(option)}{customOptions.map(option)}
      <button type="button" className="equipment-more" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>{expanded ? "− Скрыть" : "+ Другой вариант"}</button>
    </div>
    {expanded && <>
      <div className="equipment-list equipment-extra" aria-label="Другие способы приготовления">{EXTRA.map(option)}</div>
      <div className="field equipment-custom"><label htmlFor="custom-cooking-option">Свой вариант</label><div className="equipment-custom-row">
        <input id="custom-cooking-option" value={custom} maxLength={80} onChange={(event) => setCustom(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); addCustom(); } }} placeholder="Например: казан или электрогриль" />
        <button type="button" className="button button-outline" disabled={!normalized || isDuplicate || selected.length >= 12} onClick={addCustom}>Добавить</button>
      </div></div>
    </>}
  </fieldset>;
}
