"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { Recipe } from "./recipe-library";
import { filterFoods, candidateFoods } from "./nutrition-choices";
import { parseNutritionMass } from "./nutrition-mass";
import { pasteLimit, readLabelText } from "./label-text";
import SavedLabelPicker from "./SavedLabelPicker";

type Facts = { kcal: number; protein: number; fat: number; carbs: number };
type Food = { clarification_terms?: string[]; search_terms?: string[]; id: string; name: string; per_100g: Facts; source: string; source_url: string | null; kind: string };
type Item = { name: string; quantity: string | null; food_id: string | null; grams: number | null; label?: { name: string; kcal: number | null; protein: number | null; fat: number | null; carbs: number | null } | null };
type Result = { complete: boolean; note: string; missing: string[]; total: Facts; per_serving: Facts | null; items: { food_id: string | null; grams: number | null; product: Food | null; nutrients: Facts | null; match_status?: string; candidate_ids?: string[]; match_message?: string | null }[] };
type Saved = { items: Item[]; servings: number; result: Result; saved: boolean };
function NutritionSummary({ result, portions }: { result: Result; portions: number | null }) {
  const count = result.items.filter(item => item.nutrients != null).length;
  const total = result.items.length;
  const complete = result.complete && total > 0 && count === total;
  const portion = complete && portions && result.per_serving;
  const facts = portion || result.total;
  return <div className="nutrition-summary" role="status">
    <strong>{complete
      ? portion ? `На порцию · всего порций: ${portions}` : "За всё блюдо"
      : count ? `Только часть блюда · учтено ${count} из ${total}` : "Уточните продукты или массу"}</strong>
    {count > 0 && <div className="nutrition-line">
      <b>≈ {facts.kcal} ккал</b>
      <span>Белки {facts.protein} г</span>
      <span>Жиры {facts.fat} г</span>
      <span>Углеводы {facts.carbs} г</span>
    </div>}
  </div>;
}

const nutritionHeaders = { "X-Nutrition-Catalog": "russian" };
const sourceGroup = (food: Food) => food.id.startsWith("ru:") ? "russian" : food.kind === "generic" ? "reference" : "label";
const groups = [["russian", "Российские продукты"], ["reference", "Запасной справочник (USDA)"], ["label", "Другие этикетки"]] as const;
const foodCaption = (food: Food) => food.name + (sourceGroup(food) === "reference" ? " · запасной справочник USDA" : "");
const fields = [["kcal", "Ккал"], ["protein", "Белки"], ["fat", "Жиры"], ["carbs", "Углеводы"]] as const;

export default function NutritionPanel({ recipe, token = "", renderPhoto }: {
  recipe: Recipe;
  token?: string;
  renderPhoto?: (accept: (text: string) => void) => React.ReactNode;
}) {
  const [foods, setFoods] = useState<Food[]>([]);
  const [items, setItems] = useState<Item[]>([]);
  const [servings, setServings] = useState(1);
  const [result, setResult] = useState<Result | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [searches, setSearches] = useState<Record<number, string>>({});
  const [allRows, setAllRows] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saved, setSaved] = useState(false);
  const [massDrafts, setMassDrafts] = useState<Record<number, string>>({});
  const [paste, setPaste] = useState<{ index: number; text: string; tooLong?: boolean } | null>(null);
  const preview = paste?.tooLong ? { facts: null, error: "Слишком длинный фрагмент. Вставьте только пищевую ценность на 100 г." }
    : paste && paste.text.trim() ? readLabelText(paste.text) : null;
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
    setScope(owner); setPaste(null); setMassDrafts({}); setAllRows(false);
    const initial: Item[] = recipe.ingredients.map((item) => ({ ...item, food_id: null, grams: null }));
    setItems(initial); setLoading(true); setError(""); setDirty(false); setSaved(false); setResult(null); setSearches({}); setDetailsOpen(false); setServings(1);
    const calculation = recipe.id && token
      ? api<Saved>(`/api/recipes/${recipe.id}/nutrition`, { signal: controller.signal, headers: nutritionHeaders }, token)
      : api<Result>("/api/nutrition/estimate", { method: "POST", signal: controller.signal, headers: nutritionHeaders, body: JSON.stringify({ items: initial, servings: 1 }) })
        .then((result) => ({ result, servings: 1, saved: false, items: initial.map((item, index) => ({ ...item, food_id: result.items[index].food_id, grams: result.items[index].grams })) }));
    Promise.all([api<Food[]>("/api/nutrition/catalog", { signal: controller.signal, headers: nutritionHeaders }), calculation])
      .then(([catalog, value]) => {
        if (current()) {
          setFoods(withSelectedProducts(catalog, value.result)); setResult(value.result); setItems(value.items); setServings(value.servings); setSaved(value.saved); setDetailsOpen(false);
        }
      })
      .catch((caught) => { if (current()) setError(caught instanceof Error ? caught.message : "Не удалось рассчитать КБЖУ."); })
      .finally(() => { if (current()) setLoading(false); });
    return () => { controller.abort(); ++version.current; activeRequest.current?.abort(); activeRequest.current = null; };
  }, [identity, token, attempt]);
  function update(index: number, patch: Partial<Item>) { if (!ownsState()) return; if ("food_id" in patch) setPaste(p => p?.index === index ? null : p); setItems((values) => values.map((value, i) => i === index ? { ...value, ...patch } : value)); setDirty(true); setSaved(false); }
  function updateLabel(index: number, patch: Partial<NonNullable<Item["label"]>>) {
    if (!ownsState()) return;
    // Частичные правки берут текущую этикетку, сохраняя два ввода в одном обновлении.
    setItems((values) => values.map((value, i) => i === index && value.label
      ? { ...value, label: { ...value.label, ...patch } } : value));
    setDirty(true); setSaved(false);
  }
  async function calculate(event: FormEvent) {
    event.preventDefault();
    if (!ownsState() || loading || activeRequest.current || !result) return;
    if (paste) return;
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
      setMassDrafts({}); setDirty(false); setAllRows(false); setDetailsOpen(false);
    } catch (caught) { if (current()) setError(caught instanceof Error ? caught.message : "Не удалось рассчитать КБЖУ."); }
    finally {
      if (current()) setLoading(false);
      if (activeRequest.current === controller) activeRequest.current = null;
    }
  }
  const known = result?.items.filter(row => row.nutrients != null).length ?? 0;
  const massErrors = items.map((_item, index) => massDrafts[index] === undefined ? null : parseNutritionMass(massDrafts[index]).error);
  const invalid = !Number.isInteger(servings) || servings < 1 || servings > 20 || massErrors.some(Boolean) || items.some((item) => item.label
    && (!item.label.name.trim() || fields.some(([key]) => item.label![key] === null)));
  // Чужие поля, источники, расчёт и ошибки скрываются до cleanup прежнего эффекта.
  if (scope !== owner) return <section className="nutrition-panel" aria-labelledby="nutrition-title" aria-busy="true">
    <h3 id="nutrition-title">Пищевая ценность</h3><p role="status">Загружаем расчёт для этого рецепта…</p>
  </section>;
  return <section className="nutrition-panel" aria-labelledby="nutrition-title">
    <h3 id="nutrition-title">Пищевая ценность</h3>
    {dirty ? <p role="status">Условия изменены. Пересчитайте значения.</p> :
      result && <NutritionSummary result={result} portions={saved || servings > 1 ? servings : null} />}


    {result && <details className="nutrition-details" open={detailsOpen} onToggle={(event) => { if (ownsState()) setDetailsOpen(event.currentTarget.open); }}><summary>
      {result.complete ? "Порции, продукты и источники" : "Уточнить недостающие данные"}</summary>
      <p className="nutrition-note">Проверьте массу и вид продукта: сухой, сырой или готовый. Изменения при готовке не учтены.</p>
      <form onSubmit={calculate}>
      <label className="field"><span>Количество порций</span><input type="number" min="1" max="20" value={servings} required disabled={loading} onChange={(event) => { if (!ownsState()) return; setServings(Number(event.target.value)); setDirty(true); setSaved(false); }} /></label>
      {known > 0 && !allRows && <button className="text-button" type="button" onClick={() => setAllRows(true)}>
        Проверить все продукты ({items.length})
      </button>}
      {items.map((item, index) => <fieldset hidden={!allRows && result.items[index]?.nutrients != null}
        className="nutrition-item" disabled={loading} key={`${item.name}-${index}`}><legend>{item.name}{item.quantity ? ` · ${item.quantity}` : ""}</legend>
        {token && <SavedLabelPicker token={token} contextKey={JSON.stringify([identity, index])}
          ingredientName={item.name} disabled={loading} onChoose={(label) => {
            if (loading || !ownsState()) return false;
            update(index, { food_id: "manual", label }); return true;
          }} />}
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
        {item.label && <div className="manual-nutrition"><p>Значения с этикетки на 100 г</p>
          {!paste && <button className="text-button" type="button" onClick={() => {
            if (ownsState() && !loading) setPaste({ index, text: "" });
          }}>{renderPhoto && token ? "Этикетка из текста или фото" : "Вставить текст этикетки"}</button>}
          {paste?.index === index && <div className="paste-label">
            {renderPhoto && token && !loading && !paste.text && !paste.tooLong && renderPhoto(line => {
              if (!ownsState() || activeRequest.current || !readLabelText(line).facts) return;
              // Не затираем начатый вручную ввод и не восстанавливаем уже закрытый черновик.
              setPaste(previous => previous === paste ? { index, text: line } : previous);
            })}
            <label className="field"><span>Пищевая ценность на 100 г</span>
              <textarea rows={3} value={paste.text} maxLength={pasteLimit} autoComplete="off"
                spellCheck={false} aria-describedby={`label-preview-${index}`}
                placeholder="На 100 г: белки 16 г, жиры 5 г, углеводы 3 г, 121 ккал"
                onPaste={event => {
                  const input = event.currentTarget;
                  const value = input.value.slice(0, input.selectionStart) + event.clipboardData.getData("text/plain") + input.value.slice(input.selectionEnd);
                  if (value.length > pasteLimit) {
                    event.preventDefault();
                    if (ownsState()) setPaste({ index, text: "", tooLong: true });
                  }
                }}
                onChange={event => { if (ownsState()) setPaste({ index, text: event.target.value }); }} />
            </label>
            <p className="nutrition-note" role="status" id={`label-preview-${index}`}>
              {preview?.facts
                ? `Сверьте с упаковкой: ${preview.facts.kcal} ккал · белки ${preview.facts.protein} г · жиры ${preview.facts.fat} г · углеводы ${preview.facts.carbs} г`.replace(/\./g, ",")
                : preview?.error || "Вставьте только блок с упаковки. В расчёт попадут четыре числа, без исходного текста."}
            </p>
            <div className="nutrition-candidates">
              {preview?.facts && <button type="button" className="button button-outline" onClick={() => {
                if (!ownsState() || loading || !preview.facts) return;
                updateLabel(index, preview.facts);
                setPaste(null);
              }}>Заполнить четыре поля</button>}
              <button type="button" className="text-button" onClick={() => { if (ownsState()) setPaste(null); }}>Отменить вставку</button>
            </div>
          </div>}
          <label className="field"><span>Название продукта с упаковки</span><input type="text" maxLength={200} required
            aria-invalid={!item.label.name.trim()} value={item.label.name}
            onChange={(event) => updateLabel(index, { name: event.target.value })} />
            <small>{item.label.name.trim() ? "Марка, вид и жирность помогут найти этикетку позже." : "Укажите название для своей этикетки."}</small>
          </label>
          <div className="nutrition-label-fields">{fields.map(([key, title]) => <label className="field" key={key}><span>{title}</span><input type="number" min="0" max={key === "kcal" ? "1000" : "100"} step="any" required value={item.label![key] ?? ""} onChange={(event) => updateLabel(index, { [key]: event.target.value === "" ? null : Number(event.target.value) })} /></label>)}</div></div>}

      </fieldset>)}
      <button className="button button-secondary" type="submit" disabled={loading || invalid || paste !== null}>{loading ? "Рассчитываем…" : recipe.id && token ? "Пересчитать и сохранить КБЖУ" : "Пересчитать КБЖУ"}</button>
      </form>
      {!dirty && <ul className="nutrition-sources">{result.items.map((row, index) => row.product && <li key={index}>{row.product.name}: {row.product.source_url && !row.product.id.startsWith("off:") ? <a href={row.product.source_url} target="_blank" rel="noreferrer">{row.product.source}</a> : row.product.source}{row.product.id.startsWith("off:") ? " · ранее сохранённая этикетка, сверьте с упаковкой" : row.product.kind === "generic" ? " · усреднённый продукт" : " · сверьте с этикеткой"}</li>)}</ul>}
    </details>}
    {saved && !dirty && <small className="nutrition-note" role="status">Уточнения сохранены для этого рецепта.</small>}
    {!result && !loading && error && <button type="button" className="text-button"
      onClick={() => setAttempt(n => n + 1)}>Повторить расчёт</button>}
    {error && <p className="nutrition-note" role="status">{result ? error : "Расчёт пока недоступен. Рецептом можно пользоваться."}</p>}
    {loading && <p role="status">Рассчитываем пищевую ценность…</p>}
  </section>;
}
