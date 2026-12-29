import type { ManualLabelValues } from "./saved-labels";

type Facts = Omit<ManualLabelValues, "name">;
type ParsedLabel = { facts: Facts; error: null } | { facts: null; error: string };
const gramFacts = { белки: "protein", жиры: "fat", углеводы: "carbs" } as const;

export const pasteLimit = 800;
const fail = (error: string): ParsedLabel => ({ facts: null, error });

// Разбираем весь фрагмент, а не первые похожие числа из многостолбцовой таблицы.
export function readLabelText(raw: string): ParsedLabel {
  if (raw.length > pasteLimit) return fail("Оставьте только пищевую ценность на 100 г.");
  const text = raw.toLowerCase().replace(/\s+/g, " ").trim();
  const header = /^(?:пищевая(?: и энергетическая)? ценность[: ]+)?(?:на|в) 100 ?(?:грамм(?:ов|ах)?|г\.?)(?: продукта)?(?=[: ,;.]|$)/.exec(text);
  if (!header || /(?:мл|порци|процент|%)/.test(text))
    return fail("Скопируйте один блок с пометкой «на 100 г», без порций, миллилитров и процентов.");

  let rest = text.slice(header[0].length).replace(/^ *: */, "");
  const values: Partial<Facts> = {};
  let joules = false;
  while (rest) {
    // Значения в кДж можно пропустить, но нельзя подставлять вместо ккал.
    const energy = /^(?:(?:энергетическая ценность|калорийность) *(?:[:—–] *)?)?(\d{1,4}(?:[.,]\d{1,3})?) *(ккал|кдж)(?=[ ;,./]|$)/.exec(rest);
    const gram = /^(белки|жиры|углеводы) *(?:[:—–] *|-[ ]+)?(\d{1,3}(?:[.,]\d{1,3})?) *г(?=[ ;,.]|$)/.exec(rest);
    if (!gram && !energy) return fail("Нужны только белки, жиры, углеводы в граммах и энергия в ккал. Остальное можно заполнить вручную.");
    if (energy && energy[2] === "кдж") {
      if (joules) return fail("Вставьте значения для одного продукта.");
      joules = true;
    } else {
      const field = gram ? gramFacts[gram[1] as keyof typeof gramFacts] : "kcal";
      if (values[field] !== undefined) return fail("У одного показателя два значения. Оставьте одно.");
      const value = Number((gram ? gram[2] : energy![1]).replace(",", "."));
      if (value > (field === "kcal" ? 1000 : 100)) return fail("Проверьте значения и единицы на упаковке.");
      values[field] = value;
    }
    rest = rest.slice((gram || energy)![0].length);
    rest = rest.replace(/^ *[,;./]? */, "");
  }
  const { kcal, protein, fat, carbs } = values;
  if (kcal === undefined || protein === undefined || fat === undefined || carbs === undefined)
    return fail("Не хватает значений. Нужны ккал, белки, жиры и углеводы на 100 г.");
  // Целые миллиграммы не вносят погрешность при сумме ровно в 100 г.
  if ([protein, fat, carbs].reduce((sum, n) => sum + Math.round(n * 1000), 0) > 100000)
    return fail("Сумма белков, жиров и углеводов больше 100 г. Проверьте числа.");
  return { facts: { kcal, protein, fat, carbs }, error: null };
}
