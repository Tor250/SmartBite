export type NutritionMass = { grams: number | null; error: string | null };

/** Ручная масса: пустое поле остаётся неизвестным, объём и штуки не переводятся в граммы. */
export function parseNutritionMass(value: string): NutritionMass {
  if (!value.trim()) return { grams: null, error: null };
  const match = value.length <= 40 && /^\s*(\d+)(?:[.,](\d+))?\s*(г|кг|g|kg)?\s*$/i.exec(value);
  if (!match) return {
    grams: null,
    error: "Укажите граммы или килограммы, например 250 г или 0,25 кг. Штуки и объём нужно взвесить.",
  };
  const whole = match[1], fraction = match[2] || "";
  const kilograms = /^(кг|kg)$/i.test(match[3] || "");
  // Сдвигаем десятичную запись до Number, не умножаем двоичную дробь на 1000.
  const decimal = kilograms
    ? whole + (fraction + "000").slice(0, 3) + (fraction.length > 3 ? "." + fraction.slice(3) : "")
    : whole + (fraction ? "." + fraction : "");
  const grams = Number(decimal);
  if (!Number.isFinite(grams) || grams <= 0 || grams > 10000) return {
    grams: null, error: "Масса должна быть больше 0 и не больше 10 000 г.",
  };
  return { grams, error: null };
}
