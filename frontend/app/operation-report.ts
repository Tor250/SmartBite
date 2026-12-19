export type OperationsPeriod = "today" | "7d" | "30d" | "custom";

export function operationsQuery(period: OperationsPeriod, timezone: string, start = "", end = ""): string {
  if (!timezone.trim()) throw new Error("Укажите часовой пояс.");
  const params = new URLSearchParams({ period, timezone: timezone.trim() });
  if (period === "custom") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(start) || !/^\d{4}-\d{2}-\d{2}$/.test(end) || start > end) {
      throw new Error("Укажите обе даты по порядку.");
    }
    params.set("start", start); params.set("end", end);
  }
  return params.toString();
}
export function formatMetric(value: number | null | undefined, digits = 0): string {
  return value == null ? "нет данных" : new Intl.NumberFormat("ru", { maximumFractionDigits: digits }).format(value);
}


export function requestedRangeLabel(minimum: number | null, maximum: number | null): string {
  if (minimum == null || maximum == null) return "Не указана / не была записана";
  return minimum === maximum ? `${minimum} из 5` : `${minimum}–${maximum} из 5`;
}
