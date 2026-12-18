"use client";

import { FormEvent, useEffect, useState } from "react";
import { api } from "./api";
import type { Recipe } from "./recipe-library";

type Facts = { kcal: number; protein: number; fat: number; carbs: number };
type Food = { id: string; name: string; per_100g: Facts; source: string; source_url: string | null; kind: string };
type Item = { name: string; quantity: string | null; food_id: string | null; grams: number | null; label?: { name: string; kcal: number | null; protein: number | null; fat: number | null; carbs: number | null } };
type Result = { complete: boolean; note: string; missing: string[]; total: Facts; per_serving: Facts | null; items: { food_id: string | null; grams: number | null; product: Food | null }[] };
const fields = [["kcal", "Ккал"], ["protein", "Белки"], ["fat", "Жиры"], ["carbs", "Углеводы"]] as const;

export default function NutritionPanel({ recipe }: { recipe: Recipe }) {
  const [foods, setFoods] = useState<Food[]>([]);
  const [items, setItems] = useState<Item[]>([]);
  const [servings, setServings] = useState(1);
  const [result, setResult] = useState<Result | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [barcodes, setBarcodes] = useState<Record<number, string>>({});
  const [dirty, setDirty] = useState(false);
  const identity = JSON.stringify([recipe.id, recipe.title, recipe.ingredients]);
  useEffect(() => {
    const controller = new AbortController();
    const initial = recipe.ingredients.map((item) => ({ ...item, food_id: null, grams: null }));
    setItems(initial); setLoading(true); setError(""); setDirty(false); setResult(null); setBarcodes({}); setServings(1);
    Promise.all([api<Food[]>("/api/nutrition/catalog", { signal: controller.signal }),
      api<Result>("/api/nutrition/estimate", { method: "POST", signal: controller.signal, body: JSON.stringify({ items: initial, servings: 1 }) })])
      .then(([catalog, value]) => { if (!controller.signal.aborted) { setFoods(catalog); setResult(value); setItems(initial.map((item, index) => ({ ...item, food_id: value.items[index].food_id, grams: value.items[index].grams }))); } })
      .catch((caught) => { if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "Не удалось рассчитать КБЖУ."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [identity]);
  function update(index: number, patch: Partial<Item>) { setItems((values) => values.map((value, i) => i === index ? { ...value, ...patch } : value)); setDirty(true); }
  async function calculate(event: FormEvent) {
    event.preventDefault(); setLoading(true); setError("");
    try { setResult(await api<Result>("/api/nutrition/estimate", { method: "POST", body: JSON.stringify({ items, servings }) })); setDirty(false); }
    catch (caught) { setError(caught instanceof Error ? caught.message : "Не удалось рассчитать КБЖУ."); }
    finally { setLoading(false); }
  }
  async function lookup(index: number) {
    setLoading(true); setError("");
    try {
      const product = await api<Food>(`/api/nutrition/product/${encodeURIComponent(barcodes[index] || "")}`);
      setFoods((values) => [...values.filter((value) => value.id !== product.id), product]);
      update(index, { food_id: product.id, label: undefined });
    } catch (caught) { setError(caught instanceof Error ? caught.message : "Не удалось найти товар."); }
    finally { setLoading(false); }
  }
  const invalid = items.some((item) => item.label && fields.some(([key]) => item.label![key] === null));
  return <section className="nutrition-panel" aria-labelledby="nutrition-title">
    <div className="feedback-heading"><div><p className="section-overline">ПИЩЕВАЯ ЦЕННОСТЬ</p><h3 id="nutrition-title">Приблизительные КБЖУ</h3></div></div>
    <p className="nutrition-note">Проверьте выбранные продукты и массу съедобной части до приготовления. Для конкретного товара можно использовать штрихкод или данные этикетки.</p>
    {result && <><p className="nutrition-note" role="status">{dirty ? "Условия изменены — пересчитайте значения." : result.note}</p><div className="nutrition-totals" aria-label={result.complete ? "КБЖУ блюда" : "КБЖУ известной части"}>{fields.map(([key, title]) => <div key={key}><strong>{result.total[key]}{key !== "kcal" ? " г" : ""}</strong><span>{title}</span></div>)}</div>{result.per_serving && !dirty && <p className="nutrition-note">{servings === 1 ? "На порцию" : `На одну из ${servings} порций`}: {result.per_serving.kcal} ккал · Б {result.per_serving.protein} г · Ж {result.per_serving.fat} г · У {result.per_serving.carbs} г</p>}</>}
    <details className="nutrition-details"><summary>Уточнить продукты, количество и порции</summary><form onSubmit={calculate}>
      <label className="field"><span>Количество порций</span><input type="number" min="1" max="20" value={servings} required onChange={(event) => { setServings(Number(event.target.value)); setDirty(true); }} /></label>
      {items.map((item, index) => <fieldset className="nutrition-item" key={`${item.name}-${index}`}><legend>{item.name}{item.quantity ? ` · ${item.quantity}` : ""}</legend>
        <div className="nutrition-row"><label className="field"><span>Продукт для расчёта</span><select value={item.food_id ?? ""} onChange={(event) => update(index, { food_id: event.target.value || null, label: event.target.value === "manual" ? { name: item.name, kcal: null, protein: null, fat: null, carbs: null } : undefined })}><option value="">Нужно выбрать продукт</option>{foods.map((food) => <option key={food.id} value={food.id}>{food.name}</option>)}<option value="manual">Своя этикетка</option></select></label>
        <label className="field"><span>Масса, г</span><input type="number" min="0.1" max="10000" step="0.1" value={item.grams ?? ""} placeholder="Уточните массу" onChange={(event) => update(index, { grams: event.target.value ? Number(event.target.value) : null })} /></label></div>
        {item.label && <div className="manual-nutrition"><p>Значения с этикетки на 100 г</p><div className="nutrition-label-fields">{fields.map(([key, title]) => <label className="field" key={key}><span>{title}</span><input type="number" min="0" max={key === "kcal" ? "1000" : "100"} step="0.1" required value={item.label![key] ?? ""} onChange={(event) => update(index, { label: { ...item.label!, [key]: event.target.value === "" ? null : Number(event.target.value) } })} /></label>)}</div></div>}
        <details><summary>Найти конкретный товар по штрихкоду</summary><div className="equipment-custom-row"><input aria-label={`Штрихкод: ${item.name}`} inputMode="numeric" value={barcodes[index] || ""} maxLength={14} onChange={(event) => setBarcodes({ ...barcodes, [index]: event.target.value })} placeholder="8–14 цифр с упаковки" /><button type="button" className="button button-outline" disabled={loading || !/^\d{8,14}$/.test(barcodes[index] || "")} onClick={() => lookup(index)}>Найти товар</button></div></details>
      </fieldset>)}
      <button className="button button-secondary" type="submit" disabled={loading || invalid}>{loading ? "Рассчитываем…" : "Пересчитать КБЖУ"}</button>
    </form></details>
    {result && <ul className="nutrition-sources">{result.items.map((row, index) => row.product && <li key={index}>{row.product.name}: {row.product.source_url ? <a href={row.product.source_url} target="_blank" rel="noreferrer">{row.product.source}</a> : row.product.source}{row.product.kind === "generic" ? " · усреднённый продукт" : " · сверьте с этикеткой"}</li>)}</ul>}
    {error && <p className="error-box" role="alert">{error}</p>}
    {loading && <p role="status">Рассчитываем пищевую ценность…</p>}
  </section>;
}
