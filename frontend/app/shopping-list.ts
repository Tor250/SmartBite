export type Ingredient = { name: string; quantity: string | null };

function oneLine(text: string) {
  return text.replace(/\s+/gu, " ").trim();
}

function normalized(name: string) {
  return oneLine(name).toLowerCase();
}

// undefined: запасы не указывались или рецепт открыл другой человек.
// [] при известных запасах: сервер не нашёл недостающих ингредиентов.
export function initialMarks(ingredients: readonly Ingredient[], missing?: readonly string[]): boolean[] {
  const names = ingredients.map(item => normalized(item.name));
  const needed = missing && new Set(missing.map(normalized));
  // Для старых записей с несовпадающими названиями не угадываем состав запаса.
  if (needed && [...needed].every(name => names.includes(name))) {
    return names.map(name => !needed.has(name));
  }
  return names.map(name => name === "вода" || name === "кипяток");
}

export function shoppingText(ingredients: readonly Ingredient[], marked: readonly boolean[]): string {
  // Одинаковый продукт может понадобиться для разных частей блюда в разных единицах.
  return ingredients.flatMap(({ name, quantity }, index) => {
    if (marked[index]) return [];
    const amount = oneLine(quantity ?? "");
    return ["• " + oneLine(name) + (amount ? " — " + amount : "")];
  }).join("\n");
}

type Measure = { unit: "г" | "мл" | "шт"; milli: number };

function thousandths(raw: string) {
  const match = /^(\d{1,8})(?:[.,](\d{1,3}))?$/.exec(raw.trim());
  return match ? Number(match[1] + (match[2] || "").padEnd(3, "0")) : null;
}

function measured(quantity: string | null): Measure | null {
  const match = /^(\d{1,8}(?:[.,]\d{1,3})?)\s*(кг|г|мл|л|шт\.?)$/i.exec(quantity?.trim() || "");
  if (!match) return null;
  const amount = thousandths(match[1]);
  if (!amount) return null;
  const unit = match[2].toLowerCase().replace(".", "");
  return {
    unit: unit === "кг" || unit === "г" ? "г" : unit === "шт" ? "шт" : "мл",
    milli: amount * (unit === "кг" || unit === "л" ? 1000 : 1),
  };
}

function quantityText(milli: number, unit: Measure["unit"]) {
  const fraction = String(milli % 1000).padStart(3, "0").replace(/0+$/, "");
  return Math.floor(milli / 1000) + (fraction ? "," + fraction : "") + " " + unit;
}

// Запас относится к одной строке: одноимённые ингредиенты могут быть в разных единицах.
export function stockBalance(items: readonly Ingredient[], marked: readonly boolean[], available: Record<number, string>) {
  return items.map((item, index) => {
    const required = measured(item.quantity);
    const raw = marked[index] ? "" : available[index]?.trim() || "";
    const have = raw ? thousandths(raw) : 0;
    const invalid = !!raw && (!required || have === null);
    const diff = (required?.milli || 0) - (have ?? 0);
    const covered = !!marked[index] || !!required && !invalid && diff <= 0;
    const quantity = required && have && diff > 0 ? quantityText(diff, required.unit) : item.quantity;
    return {
      inputUnit: required?.unit, covered, invalid, item: { name: item.name, quantity },
      note: invalid ? "Укажите неотрицательное число, до трёх знаков после запятой." :
        !raw || !required ? "" :
        diff < 0 ? "Останется: " + quantityText(-diff, required.unit) :
        diff === 0 ? "Хватит ровно" : "Докупить: " + quantity,
    };
  });
}

// Распределяем запас между строками один раз. Не пересчитываем ложки или объём в массу.
export function shoppingStock(items: readonly Ingredient[], stock: ReadonlyMap<string, { unit: string; milli: number }>) {
  const available: Record<number, string> = {};
  const left = new Map(stock);
  items.forEach((item, index) => {
    const key = normalized(item.name).replace(/ё/g, "е");
    const amount = left.get(key);
    const need = measured(item.quantity);
    if (!need || amount?.unit !== need.unit || amount.milli <= 0) return;
    const take = Math.min(amount.milli, need.milli);
    available[index] = String(take / 1000).replace(".", ",");
    left.set(key, { unit: amount.unit, milli: amount.milli - take });
  });
  return available;
}
