import type { PriceRow } from "./purchase-budget";

export type ReceiptLine = PriceRow & { selected: boolean };

function parseLine(text: string): ReceiptLine | null {
  const match = /^([а-яёa-z][а-яёa-z -]{1,48}?(?: \d{1,2}(?:[.,]\d{1,2})?%)?) (\d{1,6})(?:[.,](\d{1,3}))? *(кг|г|гр|л|мл|шт)\.? (?:[—–-] )?(\d{1,7})(?:[,.](\d\d))?(?: *(?:₽|руб\.?|р\.))?$/i.exec(text);
  if (!match) return null;
  const [, name, whole, part, suffix, rubles, cents] = match;
  const key = name.toLowerCase();
  if (/(касс|терминал|телефон|адрес|оператор|скидк|итого|карт[аы]|наличн|оплат|фискал|ндс|балл|возврат|платёж|платеж|сдача|покупатель|чек|банк)/.test(key)) return null;
  const unit = suffix.toLowerCase();
  const amount = Number(whole + (part || "").padEnd(3, "0"));
  const size = unit === "кг" || unit === "л" ? amount : amount / 1000;
  const price = Number(rubles + (cents || "00"));
  if (!Number.isInteger(size) || size < 1 || size > 100000 || price < 1 || price > 100000000) return null;
  return { name:name.replace(/(\d),(\d)/g,"$1.$2"), size:String(size), unit:unit === "шт" ? "шт" : unit === "л" || unit === "мл" ? "мл" : "г",
    price:String(Number(rubles)) + (cents ? "," + cents : ""), selected:false };
}

export function readReceipt(raw: string) {
  if (raw.length > 5000) return null;
  const lines = raw.split(/\r\n?|\n/).map(x => x.trim().replace(/[\t \u00a0\u202f]+/g," ")).filter(Boolean);
  if (lines.length > 60) return null;
  const rows = lines.map(parseLine).filter((row): row is ReceiptLine => !!row);
  return { rows, skipped:lines.length - rows.length };
}

const normal = (s: string) => s.trim().replace(/\s+/g," ").toLowerCase();
export function selection(rows: ReceiptLine[], stock: string, prices: PriceRow[], pricing: boolean) {
  const active = rows.filter(r => r.selected);
  if (!active.length) return null;
  const seen = new Set<string>();
  const extra: PriceRow[] = [];
  for (const { name, size, price, unit } of active) {
    const key = normal(name);
    if (!key || key.length > 60 || /[,;\r\n]/.test(key) || seen.has(key)) return null;
    seen.add(key);
    extra.push({name: name.trim(), size, unit, price});
  }
  if (pricing) {
    const prior = prices.filter(r => r.name || r.size || r.price);
    if (prior.length + extra.length > 12 || prior.some(r => seen.has(normal(r.name)))) return null;
    return { prices:[...prior,...extra], stock };
  }
  const known = new Set(stock.split(/[,;\n]/).map(normal));
  const names = extra.map(r => r.name).filter(s => !known.has(normal(s)));
  if (!names.length) return null;
  const value = stock.trim() + (stock.trim() ? ", " : "") + names.join(", ");
  return value.length > 4000 ? null : { prices, stock:value };
}
