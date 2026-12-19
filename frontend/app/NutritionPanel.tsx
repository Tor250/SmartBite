"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { Recipe } from "./recipe-library";
import { filterFoods, candidateFoods, currentProductLookup } from "./nutrition-choices";

type Facts = { kcal: number; protein: number; fat: number; carbs: number };
type Food = { clarification_terms?: string[]; search_terms?: string[]; id: string; name: string; per_100g: Facts; source: string; source_url: string | null; kind: string };
type Item = { name: string; quantity: string | null; food_id: string | null; grams: number | null; label?: { name: string; kcal: number | null; protein: number | null; fat: number | null; carbs: number | null } | null };
type Result = { complete: boolean; note: string; missing: string[]; total: Facts; per_serving: Facts | null; items: { food_id: string | null; grams: number | null; product: Food | null; nutrients: Facts | null; match_status?: string; candidate_ids?: string[]; match_message?: string | null }[] };
type Saved = { items: Item[]; servings: number; result: Result; saved: boolean };
const fields = [["kcal", "Ккал"], ["protein", "Белки"], ["fat", "Жиры"], ["carbs", "Углеводы"]] as const;

export default function NutritionPanel({ recipe, token = "" }: { recipe: Recipe; token?: string }) {
  const [foods, setFoods] = useState<Food[]>([]);
  const [items, setItems] = useState<Item[]>([]);
  const [servings, setServings] = useState(1);
  const [result, setResult] = useState<Result | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [barcodes, setBarcodes] = useState<Record<number, string>>({});
  const [searches, setSearches] = useState<Record<number, string>>({});
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saved, setSaved] = useState(false);
  const version = useRef(0);
  const identity = JSON.stringify([recipe.id, recipe.title, recipe.ingredients]);
  function withSelectedProducts(catalog: Food[], value: Result): Food[] {
    const selected = value.items.flatMap((item) => item.product && item.product.id !== "manual" ? [item.product] : []);
    return [...new Map([...catalog, ...selected].map((food) => [food.id, food])).values()];
  }
  useEffect(() => {
    const controller = new AbortController();
    const operation = ++version.current;
    const initial: Item[] = recipe.ingredients.map((item) => ({ ...item, food_id: null, grams: null }));
    setItems(initial); setLoading(true); setError(""); setDirty(false); setSaved(false); setResult(null); setBarcodes({}); setSearches({}); setDetailsOpen(false); setServings(1);
    const calculation = recipe.id && token
      ? api<Saved>(`/api/recipes/${recipe.id}/nutrition`, { signal: controller.signal }, token)
      : api<Result>("/api/nutrition/estimate", { method: "POST", signal: controller.signal, body: JSON.stringify({ items: initial, servings: 1 }) })
        .then((result) => ({ result, servings: 1, saved: false, items: initial.map((item, index) => ({ ...item, food_id: result.items[index].food_id, grams: result.items[index].grams })) }));
    Promise.all([api<Food[]>("/api/nutrition/catalog", { signal: controller.signal }), calculation])
      .then(([catalog, value]) => {
        if (!controller.signal.aborted && operation === version.current) {
          setFoods(withSelectedProducts(catalog, value.result)); setResult(value.result); setItems(value.items); setServings(value.servings); setSaved(value.saved); setDetailsOpen(!value.result.complete);
        }
      })
      .catch((caught) => { if (!controller.signal.aborted && operation === version.current) setError(caught instanceof Error ? caught.message : "Не удалось рассчитать КБЖУ."); })
      .finally(() => { if (!controller.signal.aborted && operation === version.current) setLoading(false); });
    return () => { controller.abort(); ++version.current; };
  }, [identity, token]);
  function update(index: number, patch: Partial<Item>) { setItems((values) => values.map((value, i) => i === index ? { ...value, ...patch } : value)); setDirty(true); setSaved(false); }
  async function calculate(event: FormEvent) {
    event.preventDefault(); setLoading(true); setError("");
    const operation = version.current;
    try {
      const body = JSON.stringify({ items, servings });
      if (recipe.id && token) {
        const value = await api<Saved>(`/api/recipes/${recipe.id}/nutrition`, { method: "PUT", body }, token);
        if (operation !== version.current) return;
        setResult(value.result); setItems(value.items); setServings(value.servings); setSaved(value.saved);
        setFoods((catalog) => withSelectedProducts(catalog, value.result));
      } else {
        const value = await api<Result>("/api/nutrition/estimate", { method: "POST", body });
        if (operation !== version.current) return;
        setResult(value); setFoods((catalog) => withSelectedProducts(catalog, value)); setSaved(false);
      }
      setDirty(false);
    } catch (caught) { if (operation === version.current) setError(caught instanceof Error ? caught.message : "Не удалось рассчитать КБЖУ."); }
    finally { if (operation === version.current) setLoading(false); }
  }
  async function lookup(index: number) {
    const operation = version.current;
    setLoading(true); setError("");
    await currentProductLookup(
      () => api<Food>(`/api/nutrition/product/${encodeURIComponent(barcodes[index] || "")}`),
      () => operation === version.current,
      (product) => {
        setFoods((values) => [...values.filter((value) => value.id !== product.id), product]);
        update(index, { food_id: product.id, label: undefined });
      },
      (caught) => setError(caught instanceof Error ? caught.message : "Не удалось найти товар."),
      () => setLoading(false),
    );
  }
  const hasKnownData = result?.items.some((item) => item.nutrients !== null) ?? false;
  const invalid = items.some((item) => item.label && fields.some(([key]) => item.label![key] === null));
  return <section className="nutrition-panel" aria-labelledby="nutrition-title">
    <div className="feedback-heading"><div><p className="section-overline">ПИЩЕВАЯ ЦЕННОСТЬ</p><h3 id="nutrition-title">Приблизительные КБЖУ</h3></div></div>
    <p className="nutrition-note">Проверьте продукты и массу съедобной части. При взвешивании состояние должно соответствовать записи: сухой, сырой или приготовленный продукт. Для конкретного товара можно использовать штрихкод или данные этикетки.</p>
    {result && <><p className="nutrition-note" role="status">{dirty ? "Условия изменены — пересчитайте значения." : hasKnownData ? result.note : "Пока нет данных для расчёта. Уточните продукт и массу для каждого ингредиента."}</p>{hasKnownData && <div className="nutrition-totals" aria-label={result.complete ? "КБЖУ блюда" : "КБЖУ известной части"}>{fields.map(([key, title]) => <div key={key}><strong>{result.total[key]}{key !== "kcal" ? " г" : ""}</strong><span>{title}</span></div>)}</div>}{result.per_serving && !dirty && <p className="nutrition-note">{servings === 1 ? "На порцию" : `На одну из ${servings} порций`}: {result.per_serving.kcal} ккал · Б {result.per_serving.protein} г · Ж {result.per_serving.fat} г · У {result.per_serving.carbs} г</p>}</>}
    <details className="nutrition-details" open={detailsOpen} onToggle={(event) => setDetailsOpen(event.currentTarget.open)}><summary>Уточнить продукты, количество и порции</summary><form onSubmit={calculate}>
      <label className="field"><span>Количество порций</span><input type="number" min="1" max="20" value={servings} required disabled={loading} onChange={(event) => { setServings(Number(event.target.value)); setDirty(true); setSaved(false); }} /></label>
      {items.map((item, index) => <fieldset className="nutrition-item" disabled={loading} key={`${item.name}-${index}`}><legend>{item.name}{item.quantity ? ` · ${item.quantity}` : ""}</legend>
        {!item.food_id && <p className="nutrition-note">{result?.items[index]?.match_message || "Продукт пока не определён. Выберите подходящий вариант или введите данные этикетки."}</p>}
        {!item.food_id && (result?.items[index]?.candidate_ids?.length ?? 0) > 0 && <div className="nutrition-candidates" aria-label={`Варианты для уточнения: ${item.name}`}>
          {candidateFoods(foods, result?.items[index]?.candidate_ids ?? []).map((food) => <button key={food.id} type="button" className="button button-outline" onClick={() => update(index, { food_id: food.id, label: undefined })}>{food.name}</button>)}
        </div>}
        <label className="field"><span>Поиск в справочнике</span><input type="search" value={searches[index] || ""} maxLength={100} placeholder="Название или синоним продукта" onChange={(event) => setSearches((values) => ({ ...values, [index]: event.target.value }))} /></label>
        <div className="nutrition-row"><label className="field"><span>Продукт для расчёта</span><select value={item.food_id ?? ""} onChange={(event) => update(index, { food_id: event.target.value || null, label: event.target.value === "manual" ? { name: item.name, kcal: null, protein: null, fat: null, carbs: null } : undefined })}><option value="">Нужно выбрать продукт</option>{filterFoods(foods, searches[index] || "", item.food_id).map((food) => <option key={food.id} value={food.id}>{food.name}</option>)}<option value="manual">Своя этикетка</option></select></label>
        <label className="field"><span>Масса, г</span><input type="number" min="0.1" max="10000" step="0.1" value={item.grams ?? ""} placeholder="Уточните массу" onChange={(event) => update(index, { grams: event.target.value ? Number(event.target.value) : null })} /></label></div>
        {item.label && <div className="manual-nutrition"><p>Значения с этикетки на 100 г</p><div className="nutrition-label-fields">{fields.map(([key, title]) => <label className="field" key={key}><span>{title}</span><input type="number" min="0" max={key === "kcal" ? "1000" : "100"} step="0.1" required value={item.label![key] ?? ""} onChange={(event) => update(index, { label: { ...item.label!, [key]: event.target.value === "" ? null : Number(event.target.value) } })} /></label>)}</div></div>}
        <details><summary>Найти конкретный товар по штрихкоду</summary><div className="equipment-custom-row"><input aria-label={`Штрихкод: ${item.name}`} inputMode="numeric" value={barcodes[index] || ""} maxLength={14} onChange={(event) => setBarcodes({ ...barcodes, [index]: event.target.value })} placeholder="8–14 цифр с упаковки" /><button type="button" className="button button-outline" disabled={loading || !/^\d{8,14}$/.test(barcodes[index] || "")} onClick={() => lookup(index)}>Найти товар</button></div></details>
      </fieldset>)}
      <button className="button button-secondary" type="submit" disabled={loading || invalid}>{loading ? "Рассчитываем…" : recipe.id && token ? "Пересчитать и сохранить КБЖУ" : "Пересчитать КБЖУ"}</button>
    </form></details>
    {result && <ul className="nutrition-sources">{result.items.map((row, index) => row.product && <li key={index}>{row.product.name}: {row.product.source_url ? <a href={row.product.source_url} target="_blank" rel="noreferrer">{row.product.source}</a> : row.product.source}{row.product.kind === "generic" ? " · усреднённый продукт" : " · сверьте с этикеткой"}</li>)}</ul>}
    {saved && !dirty && <p className="nutrition-note" role="status">Уточнения сохранены для этого рецепта.</p>}
    {error && <p className="error-box" role="alert">{error}</p>}
    {loading && <p role="status">Рассчитываем пищевую ценность…</p>}
  </section>;
}
