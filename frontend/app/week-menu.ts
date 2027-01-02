import type { HistoryItem } from "./recipe-library";
import { libraryAvailability } from "./recipe-library";
import type { Ingredient } from "./shopping-list";

export const meals = ["Завтрак", "Обед", "Ужин"];
export type Entry = { slot: number; id: number; batches: number; done: boolean };
const day = 86400000;
function iso(ms: number) { return new Date(ms).toISOString().slice(0, 10); }

// Дату выбирают по местному календарю. В UTC считаем только номера дней.
export function monday(date: Date) {
  const local = Date.UTC(date.getFullYear(), date.getMonth(), date.getDate());
  return iso(local - ((date.getDay() + 6) % 7) * day);
}
export function shift(date: string, days: number) {
  return iso(Date.parse(date + "T00:00:00Z") + days * day);
}
export function slotLabel(week: string, slot: number) {
  const date = shift(week, Math.floor(slot / 3)).slice(5).split("-").reverse().join(".");
  return date + " · " + meals[slot % 3];
}

export function readWeek(raw: string | null): Entry[] | null {
  if (raw === null) return [];
  if (raw.length > 5000) return null;
  try {
    const data: unknown = JSON.parse(raw);
    if (!Array.isArray(data) || data.length > 21) return null;
    const slots = new Set<number>();
    const rows: Entry[] = [];
    for (const row of data) {
      if (!row || typeof row.done !== "boolean" || !Number.isSafeInteger(row.slot)
        || row.slot < 0 || row.slot >= 21 || slots.has(row.slot)
        || !Number.isSafeInteger(row.batches) || row.batches < 1 || row.batches > 10
        || !Number.isSafeInteger(row.id) || row.id < 1) return null;
      slots.add(row.slot);
      rows.push({ slot: row.slot, id: row.id, batches: row.batches, done: row.done });
    }
    return rows;
  } catch { return null; }
}

export function place(rows: Entry[], entry: Entry, from = entry.slot) {
  if (from !== entry.slot && rows.some(row => row.slot === entry.slot)) return rows;
  return [...rows.filter(row => row.slot !== from), entry].sort((a, b) => a.slot - b.slot);
}

export function usable(recipe: HistoryItem | undefined): recipe is HistoryItem {
  return !!recipe && recipe.is_saved && libraryAvailability(recipe) === "available" && !!recipe.ingredients?.length;
}

type Measure = { unit: string; milli: number };

function measure(quantity: string | null) {
  const match = /^(\d{1,5})(?:[.,](\d{1,3}))?\s*(г|кг|мл|л|шт\.?)$/i.exec(quantity?.trim() || "");
  if (!match) return null;
  const amount = Number(match[1] + (match[2] || "").padEnd(3, "0"));
  if (!amount) return null;
  const raw = match[3].toLowerCase().replace(".", "");
  const unit = raw === "кг" ? "г" : raw === "л" ? "мл" : raw;
  return { unit, milli: amount * (unit === raw ? 1 : 1000) };
}

function quantityLabel(value: Measure) {
  return String(value.milli / 1000).replace(".", ",") + " " + value.unit;
}

// Списание атомарно: если хотя бы одна строка не подходит, баланс не меняется.
function consume(free: Map<string, Measure>, dish: HistoryItem, batches: number) {
  const left = new Map(free);
  for (const { name, quantity } of dish.ingredients) {
    const key = normalized(name);
    const limit = left.get(key);
    if (!limit) continue;
    const part = measure(quantity);
    if (!part || limit.unit !== part.unit) return null;
    const milli = limit.milli - part.milli * batches;
    if (milli < 0) return null;
    left.set(key, { unit: part.unit, milli });
  }
  return left;
}

export function remainingStock(pantry: string[], amounts: Map<string, string>, rows: Entry[],
  books: Map<number, HistoryItem>): { free: Map<string, Measure>; error: string } {
  let free = new Map<string, Measure>();
  for (const key of pantry) {
    const raw = amounts.get(key)?.trim();
    if (!raw) continue;
    const value = measure(raw);
    if (!value) return { free: new Map(), error: "Уточните количество: " + key + ". Например, 250 г, 0,5 л или 3 шт." };
    free.set(key, value);
  }
  if (free.size) {
    for (const row of rows) {
      if (row.done) continue;
      const dish = books.get(row.id);
      if (!usable(dish)) return { free: new Map(), error: "В плане есть недоступный рецепт. Проверьте его, прежде чем учитывать остатки." };
      const after = consume(free, dish, row.batches);
      if (!after) return { free: new Map(), error: "Проверьте запас для блюда «" + dish.title + "»: не хватает продукта или указаны другие единицы." };
      free = after;
    }
  }
  return { free, error: "" };
}

// Складываем только одинаково названные товары в однозначных единицах.
export function groceries(rows: Entry[], recipes: Map<number, HistoryItem>) {
  const sums = new Map<string, { name: string; milli: number; unit: string }>();
  const items: Ingredient[] = [];
  let unavailable = 0;
  for (const row of rows) {
    if (row.done) continue;
    const recipe = recipes.get(row.id);
    if (!usable(recipe)) { unavailable++; continue; }
    for (const { name, quantity } of recipe.ingredients) {
      const part = measure(quantity);
      if (!part) {
        items.push({ name, quantity: row.batches === 1 ? quantity : (quantity || "по рецепту") + " × " + row.batches });
        continue;
      }
      const { unit } = part;
      const key = JSON.stringify([name.trim().toLowerCase(), unit]);
      const sum = sums.get(key) ?? { name, milli: 0, unit };
      sum.milli += part.milli * row.batches;
      sums.set(key, sum);
    }
  }
  for (const { name, milli, unit } of sums.values()) {
    items.push({ name, quantity: quantityLabel({ milli, unit }) });
  }
  return { items, unavailable };
}

function normalized(name: string) {
  return name.trim().replace(/\s+/g," ").toLowerCase().replace(/ё/g,"е");
}

function ingredientKeys(item: HistoryItem) {
  return new Set(item.ingredients.map(i => normalized(i.name)).filter(key => key && key !== "вода" && key !== "кипяток"));
}

export function pantryChoices(choices: HistoryItem[]) {
  const options = new Map<string, string>();
  for (const dish of choices.filter(usable)) {
    for (const { name } of dish.ingredients) {
      const key = normalized(name);
      if (key && key !== "вода" && key !== "кипяток" && !options.has(key)) options.set(key, name.trim());
    }
  }
  return [...options].sort((a,b) => a[1].localeCompare(b[1], "ru"));
}

type Option = { dish: HistoryItem; names: string[]; title: string };

// Для большой книги оставляем ограниченное число перспективных планов.
// Часть вариантов бережёт запас для следующего блюда, часть лучше покрывает
// выбранные продукты. Полный перебор по всей книге не выполняется.
function fitLargeStock(candidates: Option[], stock: Set<string>, free: Map<string, Measure>, slots: number) {
  type State = { picked: Option[]; last: number; left: Map<string, Measure>;
    coverage: number; used: number; other: number };
  const rank = (a: State, b: State) => b.picked.length - a.picked.length
    || b.coverage - a.coverage || b.used - a.used || a.other - b.other
    || a.picked.map(o => String(o.dish.id).padStart(16, "0")).join(":")
      .localeCompare(b.picked.map(o => String(o.dish.id).padStart(16, "0")).join(":"));
  const start: State = { picked: [], last: -1, left: free, coverage: 0, used: 0, other: 0 };
  let frontier = [start];
  let best = start;
  for (let depth = 0; depth < slots && frontier.length; depth++) {
    const preferred: State[] = [], economical: State[] = [];
    const keep = (states: State[], state: State, compare: (a: State, b: State) => number) => {
      states.push(state); states.sort(compare); if (states.length > 16) states.pop();
    };
    for (const previous of frontier) {
      for (let i = previous.last + 1; i < candidates.length; i++) {
        const option = candidates[i];
        if (previous.picked.some(o => o.dish.id === option.dish.id || o.title === option.title)) continue;
        const left = consume(previous.left, option.dish, 1);
        if (!left) continue;
        const picked = previous.picked.concat(option);
        const names = new Set(picked.flatMap(o => o.names));
        const coverage = [...names].filter(key => stock.has(key)).length;
        const used = [...free].reduce((sum, [key, initial]) =>
          sum + (initial.milli ? 1 - left.get(key)!.milli / initial.milli : 0), 0);
        const state = { picked, last: i, left, coverage, used, other: names.size - coverage };
        if (rank(state, best) < 0) best = state;
        keep(preferred, state, rank);
        keep(economical, state, (a, b) => a.used - b.used || rank(a, b));
      }
    }
    frontier = [...new Map([...preferred, ...economical].map(state =>
      [state.picked.map(o => o.dish.id).join(":"), state])).values()];
  }
  return best.picked;
}

// Для небольшого набора сохраняем точный перебор до трёх блюд.
function fitStock(options: Option[], stock: Set<string>, free: Map<string, Measure>, slots: number) {
  const candidates = options.filter(o => o.names.some(name => stock.has(name))).sort((a, b) => a.dish.id - b.dish.id);
  if (candidates.length > 50 && slots > 1) return fitLargeStock(candidates, stock, free, slots);
  let best: Option[] = [];
  let bestCoverage = 0, bestUsed = 0, bestOther = 0;
  function search(first: number, picked: Option[], left: Map<string, Measure>) {
    if (picked.length === slots) return;
    for (let i = first; i < candidates.length; i++) {
      const o = candidates[i];
      if (picked.some(p => p.dish.id === o.dish.id || p.title === o.title)) continue;
      const after = consume(left, o.dish, 1);
      if (!after) continue;
      const next = picked.concat(o);
      const names = new Set(next.flatMap(p => p.names));
      const coverage = [...names].filter(key => stock.has(key)).length;
      const used = [...free].reduce((sum, [k, start]) =>
        sum + (start.milli ? 1 - after.get(k)!.milli / start.milli : 0), 0);
      const other = names.size - coverage;
      if (next.length > best.length || (next.length === best.length && (
        coverage > bestCoverage || (coverage === bestCoverage && (
          used > bestUsed || (used === bestUsed && other < bestOther)
        ))
      ))) {
        best = next;
        bestCoverage = coverage;
        bestUsed = used;
        bestOther = other;
      }
      search(i + 1, next, after);
    }
  }
  search(0, [], free);
  return best;
}

export function planThree(start: number, rows: Entry[], books: Map<number, HistoryItem>,
  choices: HistoryItem[], pantry: string[], free = new Map<string, Measure>()) {
  type Pick = { entry: Entry; dish: HistoryItem; hits: string[]; other: number; balances: string[] };
  const draft: Pick[] = [];
  if (!Number.isInteger(start) || start < 0 || start >= 21) return draft;
  const stock = new Set(pantry.map(normalized));
  const scheduled = new Set(rows.map(r => r.id));
  const titles = new Set<string>();
  for (const row of rows) {
    const current = books.get(row.id);
    if (usable(current)) titles.add(normalized(current.title));
  }
  let options = choices.filter(usable).map(dish => ({
    dish, names: [...ingredientKeys(dish)], title: normalized(dish.title),
  }));
  let remaining = free;
  if (free.size) {
    const slots = [start, start + 3, start + 6].filter(slot => slot < 21 && !rows.some(r => r.slot === slot));
    const eligible = options.filter(o => !scheduled.has(o.dish.id) && !titles.has(o.title));
    options = fitStock(eligible, stock, free, slots.length);
  }
  const used = new Set<string>();
  // Тот же приём пищи, максимум три календарных дня в текущей неделе.
  for (let slot = start; slot < Math.min(21, start + 9); slot += 3) {
    if (rows.some(row => row.slot === slot)) continue;
    const ranked = options.filter(o => !scheduled.has(o.dish.id) && !titles.has(o.title)).map(o => {
      const hits = o.names.filter(key => stock.has(key));
      const fresh = hits.filter(key => !used.has(key));
      return { ...o, hits, fresh, other: o.names.length - hits.length };
    }).filter(o => o.hits.length).sort((a,b) =>
      b.fresh.length - a.fresh.length || b.hits.length - a.hits.length ||
      a.other - b.other || a.dish.id - b.dish.id);
    const pick = ranked[0];
    if (!pick) break;
    const { dish, title, hits, other } = pick;
    scheduled.add(dish.id);
    titles.add(title);
    for (const name of hits) used.add(name);
    const balances: string[] = [];
    if (free.size) {
      const after = consume(remaining, dish, 1);
      if (!after) return [];
      for (const [name, left] of after) {
        const before = remaining.get(name)!;
        if (before.milli === left.milli) continue;
        const spent = quantityLabel({ unit: left.unit, milli: before.milli - left.milli });
        balances.push(name + ": нужно " + spent + ", останется " + quantityLabel(left));
      }
      remaining = after;
    }
    draft.push({ entry: { slot, id: dish.id, batches: 1, done: false }, dish, hits, other, balances });
  }
  return draft;
}
