/** Проверенные справочные материалы; не задают медицинские правила или ограничения. */
export type ReadingSource = {
  id: string;
  title: string;
  publisher: string;
  url: string;
  publishedOn?: string;
  version?: string;
  reviewedOn: string;
  status: "reviewed" | "draft";
};
export type NutritionArticle = {
  id: string;
  title: string;
  audience: string;
  sourceId: string;
  paragraphs: readonly string[];
};
export type PublishedNutritionArticle = NutritionArticle & { source: ReadingSource };

export const READING_SOURCES: readonly ReadingSource[] = [
  {
    "id": "rospotrebnadzor-2025",
    "title": "Принципы здорового питания. Правила сбалансированного рациона",
    "publisher": "Роспотребнадзор",
    "url": "https://zpp.rospotrebnadzor.ru/news/federal/557400",
    "publishedOn": "2025-08-17",
    "reviewedOn": "2026-12-19",
    "status": "reviewed"
  },
  {
    "id": "who-sodium-2026",
    "title": "Сокращение потребления натрия",
    "publisher": "ВОЗ",
    "url": "https://www.who.int/ru/news-room/fact-sheets/detail/sodium-reduction",
    "publishedOn": "2026-05-11",
    "reviewedOn": "2026-12-19",
    "status": "reviewed"
  },
  {
    "id": "usda-sr-legacy-2018",
    "title": "FoodData Central: описание наборов данных",
    "publisher": "USDA",
    "url": "https://fdc.nal.usda.gov/data-documentation/",
    "version": "SR Legacy, апрель 2018",
    "reviewedOn": "2026-12-19",
    "status": "reviewed"
  }
];
export const NUTRITION_ARTICLES: readonly NutritionArticle[] = [
  {
    "id": "varied-diet",
    "title": "Разнообразие в течение дня",
    "audience": "Общие ориентиры рациона",
    "sourceId": "rospotrebnadzor-2025",
    "paragraphs": [
      "Роспотребнадзор рекомендует разнообразный рацион и приводит ориентир не менее 400 г овощей и фруктов в день, без учёта картофеля. Это относится к питанию за день, а не к каждому блюду.",
      "Один рецепт не описывает весь рацион. Выбирая блюда, учитывайте остальное питание и свои явные исключения; универсальная калорийность не определяет личную потребность."
    ]
  },
  {
    "id": "sodium-and-salt",
    "title": "Соль и натрий — разные величины",
    "audience": "Общий ориентир для взрослых",
    "sourceId": "who-sodium-2026",
    "paragraphs": [
      "ВОЗ рекомендует взрослым менее 2000 мг натрия в день — это соответствует менее 5 г соли. Учитывается весь дневной рацион, включая готовые продукты, а не только соль, добавленная при готовке.",
      "Этот ориентир не является лимитом одного рецепта или персональной нормой. SmartBite сейчас рассчитывает КБЖУ, но не суммарный натрий; индивидуальные ограничения нужно обсудить со специалистом."
    ]
  },
  {
    "id": "nutrition-estimates",
    "title": "Почему КБЖУ приблизительны",
    "audience": "Как читать расчёт в SmartBite",
    "sourceId": "usda-sr-legacy-2018",
    "paragraphs": [
      "Состав продукта зависит от образца и способа обработки. Набор SR Legacy выпущен в апреле 2018 года и больше не обновляется; он содержит усреднённые справочные значения.",
      "В SmartBite из него выбраны 46 записей. Сопоставьте продукт, массу и состояние при взвешивании: сухой рис и варёный рис — разные записи. Для конкретного товара сверяйте данные с упаковкой. Число порций меняет значение на порцию, а неполный расчёт не означает нулевую калорийность."
    ]
  }
];

export const READING_DISCLAIMER = "Справочная информация. Не является назначением лечения или индивидуальной диетой.";

const TRUSTED_ORIGINS = new Set([
  "https://zpp.rospotrebnadzor.ru",
  "https://www.who.int",
  "https://fdc.nal.usda.gov",
]);
const text = (value: unknown): value is string => typeof value === "string" && value.trim().length > 0;
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
const slug = (value: unknown): value is string => text(value) && /^[a-z][a-z0-9-]*$/.test(value);

export function isMaterialDate(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const [year, month, day] = value.split("-").map(Number);
  if (year < 1900 || month < 1 || month > 12 || day < 1 || day > 31) return false;
  return new Date(Date.UTC(year, month - 1, day)).toISOString().slice(0, 10) === value;
}

function sourceReady(value: unknown): value is ReadingSource {
  if (!record(value) || !slug(value.id) || !text(value.title) || !text(value.publisher) ||
      !text(value.url) || value.status !== "reviewed" || !isMaterialDate(value.reviewedOn)) return false;
  if (value.publishedOn !== undefined && !isMaterialDate(value.publishedOn)) return false;
  if (value.version !== undefined && !text(value.version)) return false;
  if (!value.publishedOn && !value.version) return false;
  if (typeof value.publishedOn === "string" && value.publishedOn > value.reviewedOn) return false;
  try {
    const url = new URL(value.url);
    return TRUSTED_ORIGINS.has(url.origin) && !url.username && !url.password && !url.search && !url.hash;
  } catch {
    return false;
  }
}

function articleReady(value: unknown): value is NutritionArticle {
  return record(value) && slug(value.id) && text(value.title) && text(value.audience) &&
    text(value.sourceId) && Array.isArray(value.paragraphs) && value.paragraphs.length > 0 &&
    value.paragraphs.every(text);
}

export function publishedNutritionArticles(
  articles: readonly unknown[] = NUTRITION_ARTICLES,
  sources: readonly unknown[] = READING_SOURCES,
): PublishedNutritionArticle[] {
  const validSources = new Map<string, ReadingSource>();
  const ambiguous = new Set<string>();
  for (const source of sources) {
    if (!sourceReady(source)) continue;
    if (validSources.has(source.id)) ambiguous.add(source.id);
    validSources.set(source.id, source);
  }
  const seen = new Set<string>();
  const result: PublishedNutritionArticle[] = [];
  for (const article of articles) {
    if (!articleReady(article) || seen.has(article.id) || ambiguous.has(article.sourceId)) continue;
    const source = validSources.get(article.sourceId);
    if (!source) continue;
    seen.add(article.id);
    result.push({ ...article, source });
  }
  return result;
}

export function materialDateLabel(value: string): string {
  if (!isMaterialDate(value)) return "";
  return new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" })
    .format(new Date(value + "T00:00:00Z"));
}
