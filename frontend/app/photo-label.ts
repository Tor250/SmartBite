export const packFields = { kcal: "Ккал", protein: "Белки, г", fat: "Жиры, г", carbs: "Углеводы, г" } as const;
export type PackField = keyof typeof packFields;
export type PackNumbers = Record<PackField, string>;
export const packKeys = Object.keys(packFields) as PackField[];

// Не преобразуем пустое поле в ноль. Лимиты совпадают с ручной этикеткой.
function valid(raw: string, key: PackField) {
  return /^\d{1,4}(?:[.,]\d{1,3})?$/.test(raw)
    && Number(raw.replace(",", ".")) <= (key === "kcal" ? 1000 : 100);
}

export function asPack(data: unknown): PackNumbers | null {
  if (!data || typeof data !== "object" || Array.isArray(data) || Object.keys(data).length !== packKeys.length) return null;
  const fields = data as PackNumbers;
  if (!packKeys.every(k => Object.prototype.hasOwnProperty.call(fields, k)
    && typeof fields[k] === "string" && (fields[k] === "" || valid(fields[k], k)))) return null;
  return fields;
}

export function packText(fields: PackNumbers) {
  if (!packKeys.every(k => valid(fields[k], k))) return null;
  const grams = packKeys.slice(1).reduce((sum, k) => sum + Math.round(1000 * Number(fields[k].replace(",", "."))), 0);
  if (grams > 100000) return null;
  return ("На 100 г: " + fields.kcal + " ккал, белки " + fields.protein + " г, жиры " + fields.fat
    + " г, углеводы " + fields.carbs + " г").replace(/\./g, ",");
}
