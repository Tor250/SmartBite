"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { Recipe } from "./recipe-library";
import { filterFoods, candidateFoods, currentProductLookup } from "./nutrition-choices";
import { parseNutritionMass } from "./nutrition-mass";

type Facts = { kcal: number; protein: number; fat: number; carbs: number };
type Food = { clarification_terms?: string[]; search_terms?: string[]; id: string; name: string; per_100g: Facts; source: string; source_url: string | null; kind: string };
type Item = { name: string; quantity: string | null; food_id: string | null; grams: number | null; label?: { name: string; kcal: number | null; protein: number | null; fat: number | null; carbs: number | null } | null };
type Result = { complete: boolean; note: string; missing: string[]; total: Facts; per_serving: Facts | null; items: { food_id: string | null; grams: number | null; product: Food | null; nutrients: Facts | null; match_status?: string; candidate_ids?: string[]; match_message?: string | null }[] };
type Saved = { items: Item[]; servings: number; result: Result; saved: boolean };
const nutritionHeaders = { "X-Nutrition-Catalog": "russian" };
const sourceGroup = (food: Food) => food.id.startsWith("ru:") ? "russian" : food.kind === "generic" ? "reference" : "label";
const groups = [["russian", "Российские продукты"], ["reference", "Запасной справочник (USDA)"], ["label", "Другие этикетки"]] as const;
const foodCaption = (food: Food) => food.name + (sourceGroup(food) === "reference" ? " · запасной справочник USDA" : "");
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
  const [massDrafts, setMassDrafts] = useState<Record<number, string>>({});
  const [scope, setScope] = useState<string | null>(null);
  const activeRequest = useRef<AbortController | null>(null);
  const version = useRef(0);
  const identity = JSON.stringify([recipe.id, recipe.title, recipe.ingredients]);
  const owner = JSON.stringify([identity, token]);
  const currentOwner = useRef(owner);
  currentOwner.current = owner;
  const ownsState = () => scope === owner && currentOwner.current === owner;
  function withSelectedProducts(catalog: Food[], value: Result): Food[] {
    const selected = value.items.flatMap((item) => item.product && item.product.id !== "manual" ? [item.product] : []);
    return [...new Map([...catalog, ...selected].map((food) => [food.id, food])).values()];
  }
  useEffect(() => {
    const controller = new AbortController();
    const operation = ++version.current;
    const current = () => !controller.signal.aborted && operation === version.current && currentOwner.current === owner;
    setScope(owner); setMassDrafts({});
    const initial: Item[] = recipe.ingredients.map((item) => ({ ...item, food_id: null, grams: null }));
    setItems(initial); setLoading(true); setError(""); setDirty(false); setSaved(false); setResult(null); setBarcodes({}); setSearches({}); setDetailsOpen(false); setServings(1);
    const calculation = recipe.id && token
      ? api<Saved>(`/api/recipes/${recipe.id}/nutrition`, { signal: controller.signal, headers: nutritionHeaders }, token)
      : api<Result>("/api/nutrition/estimate", { method: "POST", signal: controller.signal, headers: nutritionHeaders, body: JSON.stringify({ items: initial, servings: 1 }) })
        .then((result) => ({ result, servings: 1, saved: false, items: initial.map((item, index) => ({ ...item, food_id: result.items[index].food_id, grams: result.items[index].grams })) }));
    Promise.all([api<Food[]>("/api/nutrition/catalog", { signal: controller.signal, headers: nutritionHeaders }), calculation])
      .then(([catalog, value]) => {
        if (current()) {
          setFoods(withSelectedProducts(catalog, value.result)); setResult(value.result); setItems(value.items); setServings(value.servings); setSaved(value.saved); setDetailsOpen(!value.result.complete);
        }
      })
      .catch((caught) => { if (current()) setError(caught instanceof Error ? caught.message : "Не удалось рассчитать КБЖУ."); })
      .finally(() => { if (current()) setLoading(false); });
    return () => { controller.abort(); ++version.current; activeRequest.current?.abort(); activeRequest.current = null; };
  }, [identity, token]);
  function update(index: number, patch: Partial<Item>) { if (!ownsState()) return; setItems((values) => values.map((value, i) => i === index ? { ...value, ...patch } : value)); setDirty(true); setSaved(false); }
  async function calculate(event: FormEvent) {
    event.preventDefault();
    if (!ownsState() || loading || activeRequest.current) return;
    if (invalid) { setError("Проверьте массу и значения этикетки перед расчётом."); return; }
    const controller = new AbortController();
    activeRequest.current = controller;
    setLoading(true); setError("");
    const operation = version.current;
    const current = () => !controller.signal.aborted && operation === version.current && currentOwner.current === owner;
    try {
      const body = JSON.stringify({ items, servings });
      if (recipe.id && token) {
        const value = await api<Saved>(`/api/recipes/${recipe.id}/nutrition`, { method: "PUT", body, signal: controller.signal, headers: nutritionHeaders }, token);
        if (!current()) return;
        setResult(value.result); setItems(value.items); setServings(value.servings); setSaved(value.saved);
        setFoods((catalog) => withSelectedProducts(catalog, value.result));
      } else {
        const value = await api<Result>("/api/nutrition/estimate", { method: "POST", body, signal: controller.signal, headers: nutritionHeaders });
        if (!current()) return;
        setResult(value); setFoods((catalog) => withSelectedProducts(catalog, value)); setSaved(false);
        setItems(items.map((item, index) => value.items[index]
          ? { ...item, food_id: value.items[index].food_id, grams: value.items[index].grams } : item));
      }
      setMassDrafts({}); setDirty(false);
    } catch (caught) { if (current()) setError(caught instanceof Error ? caught.message : "Не удалось рассчитать КБЖУ."); }
    finally {
      if (current()) setLoading(false);
      if (activeRequest.current === controller) activeRequest.current = null;
    }
  }
  async function lookup(index: number) {
    if (!ownsState() || loading || activeRequest.current) return;
    const controller = new AbortController();
    activeRequest.current = controller;
    const operation = version.current;
    const current = () => !controller.signal.aborted && operation === version.current && currentOwner.current === owner;
    setLoading(true); setError("");
    try {
      await currentProductLookup(
        () => api<Food>(`/api/nutrition/product/${encodeURIComponent(barcodes[index] || "")}`, { signal: controller.signal }),
        current,
        (product) => {
          setFoods((values) => [...values.filter((value) => value.id !== product.id), product]);
          update(index, { food_id: product.id, label: undefined });
        },
        (caught) => setError(caught instanceof Error ? caught.message : "Не удалось найти товар."),
        () => setLoading(false),
      );
    } finally { if (activeRequest.current === controller) activeRequest.current = null; }
  }
  const hasKnownData = result?.items.some((item) => item.nutrients !== null) ?? false;
  const massErrors = items.map((_item, index) => massDrafts[index] === undefined ? null : parseNutritionMass(massDrafts[index]).error);
  const invalid = massErrors.some(Boolean) || items.some((item) => item.label && fields.some(([key]) => item.label![key] === null));
  // Чужие поля, источники, расчёт и ошибки скрываются до cleanup прежнего эффекта.
  if (scope !== owner) return <section className="nutrition-panel" aria-labelledby="nutrition-title" aria-busy="true">
    <h3 id="nutrition-title">Приблизительные КБЖУ</h3><p role="status">Загружаем расчёт для этого рецепта…</p>
  </section>;
  return <section className="nutrition-panel" aria-labelledby="nutrition-title">
    <div className="feedback-heading"><div><p className="section-overline">ПИЩЕВАЯ ЦЕННОСТЬ</p><h3 id="nutrition-title">Приблизительные КБЖУ</h3></div></div>
    <p className="nutrition-note">Проверьте продукты и массу съедобной части. При взвешивании состояние должно соответствовать записи: сухой, сырой или приготовленный продукт. В начале списка — конкретные российские товары по данным производителей. Выберите тот, который используете; бренд по общему названию не подставляется. USDA отмечен как запасной справочник. Также доступны штрихкод и своя этикетка.</p>
    {result && <><p className="nutrition-note" role="status">{dirty ? "Условия изменены — пересчитайте значения." : hasKnownData ? result.note : "Пока нет данных для расчёта. Уточните продукт и массу для каждого ингредиента."}</p>{hasKnownData && <div className="nutrition-totals" aria-label={result.complete ? "КБЖУ блюда" : "КБЖУ известной части"}>{fields.map(([key, title]) => <div key={key}><strong>{result.total[key]}{key !== "kcal" ? " г" : ""}</strong><span>{title}</span></div>)}</div>}{result.per_serving && !dirty && <p className="nutrition-note">{servings === 1 ? "На порцию" : `На одну из ${servings} порций`}: {result.per_serving.kcal} ккал · Б {result.per_serving.protein} г · Ж {result.per_serving.fat} г · У {result.per_serving.carbs} г</p>}</>}
    <details className="nutrition-details" open={detailsOpen} onToggle={(event) => { if (ownsState()) setDetailsOpen(event.currentTarget.open); }}><summary>Уточнить продукты, количество и порции</summary><form onSubmit={calculate}>
      <label className="field"><span>Количество порций</span><input type="number" min="1" max="20" value={servings} required disabled={loading} onChange={(event) => { if (!ownsState()) return; setServings(Number(event.target.value)); setDirty(true); setSaved(false); }} /></label>
      {items.map((item, index) => <fieldset className="nutrition-item" disabled={loading} key={`${item.name}-${index}`}><legend>{item.name}{item.quantity ? ` · ${item.quantity}` : ""}</legend>
        {!item.food_id && <p className="nutrition-note">{result?.items[index]?.match_message || "Продукт пока не определён. Выберите подходящий вариант или введите данные этикетки."}</p>}
        {!item.food_id && (result?.items[index]?.candidate_ids?.length ?? 0) > 0 && <div className="nutrition-candidates" aria-label={`Варианты для уточнения: ${item.name}`}>
          {candidateFoods(foods, result?.items[index]?.candidate_ids ?? []).map((food) => <button key={food.id} type="button" className="button button-outline" onClick={() => update(index, { food_id: food.id, label: undefined })}>{foodCaption(food)}</button>)}
        </div>}
        <label className="field"><span>Поиск в справочнике</span><input type="search" value={searches[index] || ""} maxLength={100} placeholder="Название или синоним продукта" onChange={(event) => { if (ownsState()) setSearches((values) => ({ ...values, [index]: event.target.value })); }} /></label>
        <div className="nutrition-row"><label className="field"><span>Продукт для расчёта</span><select value={item.food_id ?? ""} onChange={(event) => update(index, { food_id: event.target.value || null, label: event.target.value === "manual" ? { name: item.name, kcal: null, protein: null, fat: null, carbs: null } : undefined })}><option value="">Нужно выбрать продукт</option>{groups.map(([group, title]) => { const matches = filterFoods(foods, searches[index] || "", item.food_id).filter((food) => sourceGroup(food) === group); return matches.length ? <optgroup key={group} label={title}>{matches.map((food) => <option key={food.id} value={food.id}>{food.name}</option>)}</optgroup> : null; })}<option value="manual">Своя этикетка</option></select></label>
        <label className="field"><span>Масса съедобной части, г или кг</span><input type="text" inputMode="decimal" maxLength={40}
          value={massDrafts[index] ?? (item.grams == null ? "" : String(item.grams))} placeholder="250 г или 0,25 кг"
          aria-invalid={Boolean(massErrors[index])} aria-describedby={`nutrition-mass-${index}-hint`}
          onChange={(event) => {
            if (!ownsState()) return;
            const value = event.target.value;
            setMassDrafts((drafts) => ({ ...drafts, [index]: value }));
            update(index, { grams: parseNutritionMass(value).grams });
          }} /><small id={`nutrition-mass-${index}-hint`} role={massErrors[index] ? "alert" : undefined}>
            {massErrors[index] || "Без единицы — граммы. Массу штук и объёмов уточните взвешиванием."}
          </small></label></div>
        {item.label && <div className="manual-nutrition"><p>Значения с этикетки на 100 г</p><div className="nutrition-label-fields">{fields.map(([key, title]) => <label className="field" key={key}><span>{title}</span><input type="number" min="0" max={key === "kcal" ? "1000" : "100"} step="0.1" required value={item.label![key] ?? ""} onChange={(event) => update(index, { label: { ...item.label!, [key]: event.target.value === "" ? null : Number(event.target.value) } })} /></label>)}</div></div>}
        <details><summary>Найти конкретный товар по штрихкоду</summary><div className="equipment-custom-row"><input aria-label={`Штрихкод: ${item.name}`} inputMode="numeric" value={barcodes[index] || ""} maxLength={14} onChange={(event) => { if (ownsState()) setBarcodes({ ...barcodes, [index]: event.target.value }); }} placeholder="8–14 цифр с упаковки" /><button type="button" className="button button-outline" disabled={loading || !/^\d{8,14}$/.test(barcodes[index] || "")} onClick={() => lookup(index)}>Найти товар</button></div></details>
      </fieldset>)}
      <button className="button button-secondary" type="submit" disabled={loading || invalid}>{loading ? "Рассчитываем…" : recipe.id && token ? "Пересчитать и сохранить КБЖУ" : "Пересчитать КБЖУ"}</button>
    </form></details>
    {result && <ul className="nutrition-sources">{result.items.map((row, index) => row.product && <li key={index}>{row.product.name}: {row.product.source_url ? <a href={row.product.source_url} target="_blank" rel="noreferrer">{row.product.source}</a> : row.product.source}{row.product.kind === "generic" ? " · усреднённый продукт" : " · сверьте с этикеткой"}</li>)}</ul>}
    {saved && !dirty && <p className="nutrition-note" role="status">Уточнения сохранены для этого рецепта.</p>}
    {error && <p className="error-box" role="alert">{error}</p>}
    {loading && <p role="status">Рассчитываем пищевую ценность…</p>}
  </section>;
}
