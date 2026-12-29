"use client";

import { useState } from "react";
import type { Ingredient } from "./shopping-list";
import { estimate, lineCost, rowsFor, rubles, type Quote } from "./shopping-cost";

type Props = { ingredients: readonly Ingredient[]; marks: boolean[]; incomplete?: boolean };
const blank: Quote = { price: "", size: "" };

export default function ShoppingCost({ ingredients, marks, incomplete }: Props) {
  const [quotes, setQuotes] = useState<Record<string, Quote>>({});
  const [budget, setBudget] = useState("");
  const [location, setLocation] = useState("");
  const [date, setDate] = useState("");
  const rows = rowsFor(ingredients, marks);
  const total = estimate(rows, quotes, incomplete ? "" : budget);
  const update = (key: string, patch: Partial<Quote>) => setQuotes(all => ({
    ...all, [key]: { ...(all[key] || blank), ...patch },
  }));

  return <details className="shopping-cost" hidden={!rows.length}>
    <summary>Сколько стоит докупить</summary>
    <p>Введите свои цены для оставшихся продуктов. Данные не отправляются в магазин и не сохраняются после ухода со страницы.</p>
    <div className="cost-fields">
      <label>Магазин или город<input type="text" maxLength={70} value={location} placeholder="Необязательно"
        onChange={e => setLocation(e.target.value)} /></label>
      <label>Дата цен<input type="date" value={date} onChange={e => setDate(e.target.value)} /></label>
      <label>Бюджет, ₽<input inputMode="decimal" maxLength={11} value={budget} placeholder="Например, 500"
        onChange={e => setBudget(e.target.value)} /></label>
    </div>
    {rows.map(row => {
      const q = quotes[row.key] || blank;
      const unit = row.unit || q.unit || "г";
      const base = unit === "г" ? "кг" : "л";
      const cost = lineCost(row, q);
      return <fieldset key={row.key}>
        <legend>{row.name} · {row.amount ? row.amount + " " + unit : row.hint}</legend>
        <div className="cost-fields">
          {!row.unit && <>
            <label>Единицы<select value={unit}
              onChange={e => setQuotes(all => ({ ...all, [row.key]: { ...blank, unit: e.target.value } }))}>
              <option>г</option><option>мл</option><option>шт</option>
            </select></label>
            <label>Нужно, {unit}<input value={q.need || ""} inputMode="decimal" maxLength={12}
              onChange={e => update(row.key, { need: e.target.value })} /></label>
          </>}
          {unit !== "шт" && <label>Как покупаете<select value={q.loose ? "loose" : "pack"}
            onChange={e => update(row.key, { loose:e.target.value === "loose", price:"", size:"" })}>
            <option value="pack">Упаковка</option><option value="loose">По цене за {base}</option>
          </select></label>}
          {!q.loose && <label>В упаковке, {unit}<input inputMode={unit === "шт" ? "numeric" : "decimal"}
            maxLength={12} value={q.size} placeholder={unit === "шт" ? "1" : "500"}
            onChange={e => update(row.key, { size:e.target.value })} /></label>}
          <label>Цена за {q.loose ? base : "упаковку"}, ₽<input inputMode="decimal" maxLength={11} value={q.price}
            onChange={e => update(row.key, { price:e.target.value })} /></label>
        </div>
        <p>{!cost ? "Уточните количество и цену." :
          <>{cost.count !== null && String(cost.count) + " уп. · "}{rubles(cost.pay)} на кассе · по рецепту {rubles(cost.portion)}</>}</p>
      </fieldset>;
    })}
    <div role="status" className="cost-total">
      {incomplete && <p>Пропущены недоступные блюда. Сумма только по показанным продуктам.</p>}
      <strong>{total.unknown ? "Известная часть" : "На кассе"}: {total.pay === null ? "нет данных" : rubles(total.pay)}</strong>
      {total.portion !== null && <span>Из покупок уйдёт в блюда: {rubles(total.portion)}</span>}
      {total.unknown > 0 && <span>Без расчёта: {total.unknown} из {rows.length}</span>}
      {total.message && <span>{total.message}</span>}
      {(location.trim() || date) && <small>{[location.trim(), date.split("-").reverse().join(".")].filter(Boolean).join(" · ")}</small>}
    </div>
    <button className="text-button" type="button" onClick={() => {
      setQuotes({}); setBudget(""); setLocation(""); setDate("");
    }}>Очистить расчёт</button>
  </details>;
}
