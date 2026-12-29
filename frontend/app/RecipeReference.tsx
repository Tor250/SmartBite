"use client";

import { useState } from "react";
import { cleanReference, referenceDraft } from "./recipe-reference";

type Props = { wishes: string; onApply: (value: string) => void; onCancel: () => void };

export default function RecipeReference({ wishes, onApply, onCancel }: Props) {
  const [source, setSource] = useState("");
  const [change, setChange] = useState("");
  const checked = referenceDraft(wishes, source, change);
  return <section className="recipe-reference" aria-label="Адаптация рецепта">
    <strong>Подстроить рецепт под себя</strong>
    <p>Вставьте название, состав и основные шаги без личных данных. Ссылки не открываем.</p>
    <label className="field"><span>Текст рецепта</span>
      <textarea rows={5} value={source} placeholder={"Оладьи из кабачка\nКабачок, яйцо, мука…\nНатрите кабачок…"}
        onChange={event => setSource(event.target.value)} />
    </label>
    {source && source !== cleanReference(source) && <button className="text-button" type="button"
      onClick={() => setSource(cleanReference(source))}>Убрать лишние пробелы, пустые строки и ссылки</button>}
    <label className="field"><span>Что поменять?</span>
      <textarea rows={2} placeholder="Запечь вместо жарки, сделать на двоих" value={change}
        onChange={event => setChange(event.target.value)} />
      <small>Запрещённые продукты укажите в «Аллергии и ограничения». Пожелания их не заменяют.</small>
    </label>
    {checked.draft && <div>
      <strong>Пожелания после добавления · {checked.draft.length} / 1000</strong>
      <p className="recipe-reference-preview">{checked.draft}</p>
    </div>}
    {checked.error && source && <span role="status">{checked.error}</span>}
    <div>
      <button type="button" className="button button-outline" disabled={!!checked.error || !checked.draft}
        onClick={() => { if (!checked.error && checked.draft) onApply(checked.draft); }}>Перенести в пожелания</button>
      <button type="button" className="text-button" onClick={onCancel}>Отменить</button>
    </div>
    <small>Введённый текст попадёт в обычный запрос после нажатия «Подобрать рецепт» и может сохраниться в истории.</small>
  </section>;
}
