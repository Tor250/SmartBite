"use client";
import { FormEvent, useEffect, useState } from "react";
import { api } from "./api";
import { downloadOperationsCsv, visibleOperationsReport } from "./operation-csv";
import type { OperationsSnapshot } from "./operation-csv";
import { OperationsPeriod, operationsQuery, formatMetric, requestedRangeLabel } from "./operation-report";

type Summary = {
  operations: number; requests: number; successful_requests: number; successes: number;
  success_rate: number | null; outcomes: Record<string, number>;
  provider_calls: number; provider_attempts: number; retries: number; recovered_requests: number;
  http_429: number; http_503: number; pending_attempts: number;
  latency_p50_ms: number | null; latency_p95_ms: number | null;
  input_tokens: number | null; output_tokens: number | null; thought_tokens: number | null; total_tokens: number | null;
  input_token_calls?: number; output_token_calls?: number; estimated_cost?: number | null;
  unknown_input_calls: number; unknown_output_calls: number;
};
type ScoreSummary = { count: number; mean: number | null; distribution: Record<string, number> };
type Activity = { presented: number; saved: number; rated: number; share_created: number; liked: number; suitable: number; taste: ScoreSummary; clarity: ScoreSummary; coverage: string };
type ModeSettings = { mode: string; requests: number; difficulty_ranges: { minimum: number | null; maximum: number | null; requests: number }[]; equipment: Record<string, number>; equipment_not_specified: number };
export type Report = {
  period?: OperationsPeriod; start_utc?: string; end_utc_exclusive?: string; first_record_at?: string | null;
  requested_difficulty?: Record<string, number>; equipment?: Record<string, number>;
  timezone: string; start_date: string; end_date: string; retention_days: number; coverage: string; totals: Summary;
  product_activity: Activity;
  repeat_presentations?: {
    one_or_more: number; two_or_more: number; three_or_more: number; multiple_days: number;
  };
  settings_by_mode: ModeSettings[];
  by_operation: (Summary & { operation: string; mode: string; provider: string })[];
};
const operations: Record<string, string> = { generate: "Подбор", clarify: "Уточнение", adjust: "Небольшая правка", replace: "Другой вариант", ai_review: "ИИ-проверка" };
const outcomes: Record<string, string> = { success: "Успех", refused: "Отказ модели", validation_rejected: "Отклонён проверкой", provider_http: "HTTP-ошибка поставщика", network: "Сбой соединения", timeout: "Тайм-аут", busy: "Сервис занят", cancelled: "Отменён", invalid_json: "Неверный JSON", invalid_response: "Неверный ответ", check_unavailable: "Проверка недоступна", provider_response: "Сбой ответа поставщика" };

const equipmentLabels: Record<string, string> = {
  pan: "Сковорода", pot: "Кастрюля", stove: "Плита", oven: "Духовка", microwave: "Микроволновка",
  no_heat: "Без нагрева", multicooker: "Мультиварка", air_fryer: "Аэрогриль",
  cookware: "Другая посуда для плиты", baking: "Формы и принадлежности для выпечки",
  appliance: "Другая стандартная техника", utensil: "Стандартные принадлежности", other: "Другое",
};

export default function OperationsReport({ token }: { token: string }) {
  const [period, setPeriod] = useState<OperationsPeriod>("7d"), [timezone, setTimezone] = useState("Europe/Moscow");
  const [start, setStart] = useState(""), [end, setEnd] = useState("");
  const [query, setQuery] = useState(() => operationsQuery("7d", "Europe/Moscow"));
  const [version, setVersion] = useState(0), [snapshot, setSnapshot] = useState<OperationsSnapshot | null>(null);
  const [loading, setLoading] = useState(true), [error, setError] = useState("");
  const [downloadError, setDownloadError] = useState("");
  const report = visibleOperationsReport(snapshot, { owner: token, query, revision: version, loading, error });
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError(""); setDownloadError(""); setSnapshot(null);
    api<Report>(`/api/admin/operations?${query}`, { signal: controller.signal }, token)
      .then((value) => { if (!controller.signal.aborted) setSnapshot({ owner: token, query, revision: version, report: value }); })
      .catch((caught) => { if (!controller.signal.aborted) setError(caught instanceof Error ? caught.message : "Не удалось загрузить статистику."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [token, query, version]);
  function apply(event: FormEvent) {
    event.preventDefault();
    try { setQuery(operationsQuery(period, timezone, start, end)); setVersion((value) => value + 1); setError(""); }
    catch (caught) { setError(caught instanceof Error ? caught.message : "Проверьте период."); }
  }
  function download() {
    if (!report) return;
    setDownloadError("");
    try { downloadOperationsCsv(report); }
    catch { setDownloadError("Не удалось сохранить CSV. Обновите отчёт и попробуйте ещё раз."); }
  }
  const total = report?.totals;
  return <section className="operations-report" aria-label="Статистика операций">
    <h3>Операции за период</h3>
    <form className="operations-period" onSubmit={apply}>
      <label className="field"><span>Период</span><select value={period} onChange={(e) => setPeriod(e.target.value as OperationsPeriod)}><option value="today">Сегодня</option><option value="7d">7 дней</option><option value="30d">30 дней</option><option value="custom">Свои даты</option></select></label>
      <label className="field"><span>Часовой пояс</span><input value={timezone} onChange={(e) => setTimezone(e.target.value)} maxLength={80} required /></label>
      {period === "custom" && <><label className="field"><span>С даты</span><input type="date" value={start} onChange={(e) => setStart(e.target.value)} required /></label><label className="field"><span>По дату включительно</span><input type="date" value={end} onChange={(e) => setEnd(e.target.value)} required /></label></>}
      <button className="button button-outline" disabled={loading} type="submit">{loading ? "Загружаем…" : "Показать / обновить"}</button>
    </form>
    {error && <p className="error-box" role="alert">{error}</p>}
    {loading ? <p role="status">Загружаем статистику…</p> : !error && report && total && <>
      <p>{report.start_date} — {report.end_date}, {report.timezone}. Хранение: {report.retention_days} дней.</p>
      <div className="filter-actions"><button className="button button-outline" type="button" onClick={download}>Скачать CSV</button><small>Точные агрегаты загруженного отчёта. «Нет данных» не означает ноль.</small></div>
      {downloadError && <p className="error-box" role="alert">{downloadError}</p>}
      <div className="analytics-cards">
        <div><strong>{total.requests}</strong><span>запросов подбора / доработки</span></div>
        <div><strong>{total.successful_requests} / {total.requests}</strong><span>успешных · {formatMetric(total.success_rate == null ? null : total.success_rate * 100, 1)}{total.success_rate == null ? "" : "%"}</span></div>
        <div><strong>{total.provider_attempts}</strong><span>HTTP-попыток поставщика</span></div>
        <div><strong>{total.retries} / {total.recovered_requests}</strong><span>повторов / восстановленных запросов</span></div>
        <div><strong>{total.http_429} / {total.http_503}</strong><span>ответов поставщика 429 / 503</span></div>
        <div><strong>{formatMetric(total.latency_p50_ms == null ? null : total.latency_p50_ms / 1000, 2)} / {formatMetric(total.latency_p95_ms == null ? null : total.latency_p95_ms / 1000, 2)}</strong><span>p50 / p95, секунд</span></div>
      </div>
      <p>Результаты запросов: {Object.entries(total.outcomes).map(([name, count]) => `${outcomes[name] || name}: ${count}`).join(" · ") || "пока нет данных"}.</p>
      {total.pending_attempts > 0 && <p>Для {total.pending_attempts} HTTP-попыток исход ещё не был известен при завершении запроса.</p>}
      <div className="operations-table"><table><thead><tr><th>Операция / режим</th><th>Поставщик</th><th>Операций</th><th>Успешных</th><th>HTTP-попыток</th></tr></thead><tbody>{report.by_operation.map((row) => <tr key={`${row.operation}-${row.mode}-${row.provider}`}><td>{operations[row.operation] || row.operation} · {row.mode === "from_products" ? "из продуктов" : "по настроению"}</td><td>{row.provider}</td><td>{row.operations}</td><td>{row.successes}</td><td>{row.provider_attempts}</td></tr>)}</tbody></table></div>
      <h3>Выбранные настройки по режимам</h3>
      <p>Пожелание сложности: 1 — легко, 5 — сложно. Подборы и доработки учитываются по одному разу, включая неуспешные. Оценка готового рецепта сюда не подставляется.</p>
      {report.settings_by_mode.length ? report.settings_by_mode.map((group) => <section key={group.mode}>
        <h4>{group.mode === "from_products" ? "Из продуктов" : "По настроению"} · {group.requests} запросов</h4>
        <div className="operations-table"><table><thead><tr><th>Желаемая сложность</th><th>Запросов</th></tr></thead><tbody>
          {group.difficulty_ranges.map((range) => <tr key={`${range.minimum}-${range.maximum}`}><td>{requestedRangeLabel(range.minimum, range.maximum)}</td><td>{range.requests}</td></tr>)}
        </tbody></table></div>
        <p>Способы и принадлежности: {Object.entries(group.equipment).map(([code, count]) => `${equipmentLabels[code] || "Другой вариант"}: ${count}`).join(" · ") || "не выбирали"}. Без выбора: {group.equipment_not_specified}.</p>
      </section>) : <p>В этом периоде пока нет записанных настроек.</p>}
      <small>В одном запросе могут быть несколько способов: их сумма может превышать число запросов. Свободные названия учитываются как «Другое». Прежние диапазоны из комментариев не восстанавливаются.</small>
      <h3>Этапы использования за период</h3>
      <div className="analytics-cards">
        <div><strong>{total.requests}</strong><span>запросов подбора / доработки</span></div>
        <div><strong>{report.product_activity.presented}</strong><span>подтверждений показа рецепта</span></div>
        <div><strong>{report.product_activity.saved}</strong><span>сохранений в избранное</span></div>
        <div><strong>{report.product_activity.rated}</strong><span>изменений оценок / признаков</span></div>
        <div><strong>{report.product_activity.share_created}</strong><span>созданных ссылок</span></div>
      </div>
      <p>Отмечено «понравилось»: {report.product_activity.liked}; «подходит»: {report.product_activity.suitable}.</p>
      {[["Вкус", report.product_activity.taste], ["Понятность шагов", report.product_activity.clarity]].map(([label, value]) => {
        const score = value as ScoreSummary;
        return <p key={label as string}>{label as string}: {score.count} значений, среднее — {formatMetric(score.mean, 2)}. Распределение: {Object.entries(score.distribution).map(([mark, count]) => `${mark}: ${count}`).join(" · ")}.</p>;
      })}
      <small>{report.product_activity.coverage}</small>
      {report.repeat_presentations && <section aria-label="Повторные показы">
        <h3>Сколько аккаунтов получили новые рецепты</h3>
        <div className="analytics-cards">
          <div><strong>{report.repeat_presentations.one_or_more}</strong><span>хотя бы один показ</span></div>
          <div><strong>{report.repeat_presentations.two_or_more}</strong><span>два показа и более</span></div>
          <div><strong>{report.repeat_presentations.three_or_more}</strong><span>три показа и более</span></div>
          <div><strong>{report.repeat_presentations.multiple_days}</strong><span>показы в разные дни</span></div>
        </div>
        <p>Считаем подтверждённые показы новых подборов за выбранный период ({report.timezone}).
          Гости и доработки не входят. Группы не складываются: например, три показа входят и в число «два и более».</p>
        <small>Доступны только сохранившиеся подтверждения. Два показа в один день не означают возврат в другой день. Это не удержание на седьмой день (D7).</small>
      </section>}
      <p>Токены: вход — {formatMetric(total.input_tokens)}, выход — {formatMetric(total.output_tokens)}; на рассуждения — {formatMetric(total.thought_tokens)}, всего — {formatMetric(total.total_tokens)}. Не получен расход входа для {total.unknown_input_calls} вызовов, выхода — для {total.unknown_output_calls}. Стоимость не рассчитывается: тариф не задан.</p>
      <small>{report.coverage}</small>
    </>}
  </section>;
}
