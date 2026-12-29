import type { Ingredient } from "./shopping-list";

export type Quote = { price: string; size: string; need?: string; unit?: string; loose?: boolean };
export type Row = { key: string; name: string; amount: string; unit: string; hint: string };

function decimal(raw: string, digits: number) {
  const match = /^([0-9]{1,8})(?:[.,]([0-9]{1,3}))?$/.exec(raw.trim());
  if (!match || (match[2]?.length || 0) > digits) return null;
  return BigInt(match[1] + (match[2] || "").padEnd(digits, "0"));
}

export function money(value: string) { return decimal(value, 2); }

export function rubles(cents: bigint) {
  const raw = String(cents).padStart(3, "0");
  const fraction = raw.endsWith("00") ? "" : "," + raw.slice(-2);
  return raw.slice(0, -2).replace(/\B(?=(\d{3})+(?!\d))/g, " ") + fraction + " ₽";
}

export function rowsFor(items: readonly Ingredient[], marked: readonly boolean[]) {
  const groups = new Map<string, Row & { sum: number }>();
  items.forEach(({ name, quantity }, i) => {
    if (marked[i]) return;
    const match = /^(\d{1,5}(?:[.,]\d{1,3})?)\s*(г|кг|мл|л|шт\.?)$/i.exec(quantity?.trim() || "");
    const amount = match && decimal(match[1], 3);
    if (!match || !amount) {
      const key = JSON.stringify([i, name, quantity]);
      groups.set(key, { key, name, amount:"", unit:"", hint:quantity?.trim() || "Количество не указано", sum:0 });
      return;
    }
    const raw = match[2].toLowerCase().replace(".", "");
    const unit = raw === "кг" ? "г" : raw === "л" ? "мл" : raw;
    const key = JSON.stringify([name.trim().toLowerCase().replace(/\s+/g," "), unit]);
    const row = groups.get(key) || { key, name, amount:"", unit, hint:"", sum:0 };
    row.sum += Number(amount) * (raw === unit ? 1 : 1000);
    row.amount = String(row.sum / 1000).replace(".", ",");
    groups.set(key, row);
  });
  return [...groups.values()];
}

export function lineCost(row: Row, quote?: Quote) {
  if (!quote) return null;
  const unit = row.unit || quote.unit || "г";
  const need = decimal(row.amount || quote.need || "", 3);
  const loose = quote.loose && unit !== "шт";
  if (unit === "шт" && !/^\d+$/.test(quote.size.trim())) return null;
  const size = decimal(loose ? "1000" : quote.size, 3);
  const price = money(quote.price);
  if (!need || !size || price === null) return null;
  const portion = (need * price + size / BigInt(2)) / size;
  const count = loose ? null : (need + size - BigInt(1)) / size;
  return { portion, count, pay: count === null ? portion : count * price };
}

export function estimate(rows: Row[], quotes: Record<string, Quote>, budget: string) {
  let pay = BigInt(0), portion = BigInt(0), unknown = 0;
  for (const row of rows) {
    const cost = lineCost(row, quotes[row.key]);
    if (cost === null) { unknown++; continue; }
    pay += cost.pay;
    portion += cost.portion;
  }
  const cap = money(budget);
  const message = !budget.trim() ? "" : cap === null ? "Укажите бюджет в рублях и копейках." :
    pay > cap ? "Выше бюджета" + (unknown ? " минимум" : "") + " на " + rubles(pay - cap) :
    unknown ? "Для сравнения с бюджетом заполните остальные позиции." :
    pay === cap ? "Ровно в бюджет" : "Остаётся " + rubles(cap - pay);
  return { pay: rows.length === unknown ? null : pay, portion: rows.length === unknown ? null : portion, unknown, message };
}
