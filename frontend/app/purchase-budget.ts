export type PriceRow = { name: string; size: string; unit: string; price: string };
export const blankPrice = (): PriceRow => ({ name: "", size: "", unit: "г", price: "" });

function money(value: string) {
  const match = /^([0-9]{1,7})(?:[,.]([0-9]{1,2}))?$/.exec(value.trim());
  if (!match) return null;
  const amount = Number(match[1] + (match[2] || "").padEnd(2, "0"));
  return amount > 0 && amount <= 100000000 ? amount : null;
}

export function budgetForm(limit: string, rows: PriceRow[]) {
  const max_kopecks = money(limit);
  if (!max_kopecks || rows.length < 1 || rows.length > 12) return null;
  const offers = [];
  const names = new Set<string>();
  for (const row of rows) {
    const name = row.name.trim().replace(/\s+/g," ");
    const key = name.toLowerCase();
    const price_kopecks = money(row.price);
    const size = Number(row.size);
    if (!/^[а-яёa-z][а-яёa-z0-9 .%,-]{0,59}$/i.test(name) || names.has(key)
      || !/^\d{1,6}$/.test(row.size) || size < 1 || size > 100000
      || !["г","мл","шт"].includes(row.unit) || !price_kopecks) return null;
    names.add(key);
    offers.push({ name, size, unit: row.unit, price_kopecks });
  }
  return { max_kopecks, offers };
}

export function displayPrice(kopecks: number) {
  return Math.floor(kopecks / 100) + (kopecks % 100 ? "," + String(kopecks % 100).padStart(2, "0") : "") + " ₽";
}
