"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { api, ApiError } from "./api";
import {
  FEEDBACK_STATUS_LABELS, FeedbackFilters, FeedbackViewState, StoredFeedbackState,
  decodeFeedbackPage, feedbackApiPath, feedbackPagePath, readFeedbackFilters, visibleFeedbackState,
} from "./feedback-reports";

type ViewProps = {
  state: FeedbackViewState; applied: FeedbackFilters; draft: FeedbackFilters;
  onDraft: (name: "kind" | "processing_status", value: string) => void;
  onApply: (event: FormEvent<HTMLFormElement>) => void; onReset: () => void;
  onPage: (page: number) => void; onRefresh: () => void; onNew: () => void; onLogin: () => void;
};

function dateLabel(value: string) {
  return new Date(value.replace(/(\.\d{3})\d+(?=Z|\+00:00$)/, "$1")).toLocaleString("ru-RU");
}

export function FeedbackReportsView({ state, applied, draft, onDraft, onApply, onReset, onPage, onRefresh, onNew, onLogin }: ViewProps) {
  const data = state.status === "ready" ? state.data : null;
  const loading = state.status === "loading";
  const authRequired = state.status === "error" && state.authRequired;
  return <section className="profile-panel my-feedback" aria-labelledby="my-feedback-title">
    <div className="library-heading"><div><p className="section-overline">ОБРАТНАЯ СВЯЗЬ С СЕРВИСОМ</p>
      <h1 id="my-feedback-title" tabIndex={-1}>Мои обращения</h1>
      <p>Здесь сообщения, отправленные из вашего аккаунта. Срок хранения — до {data?.retention_days ?? 30} дней.</p>
    </div><button className="button button-primary" type="button" onClick={onNew} disabled={authRequired}>Новое обращение</button></div>
    <Link href="/profile" className="text-button">Вернуться в профиль</Link>
    <form className="profile-card my-feedback-filters" onSubmit={onApply}>
      <label className="field" htmlFor="my-feedback-kind"><span>Тип обращения</span>
        <select id="my-feedback-kind" value={draft.kind} onChange={(event) => onDraft("kind", event.target.value)}>
          <option value="all">Все типы</option><option value="feedback">Отзывы и предложения</option><option value="problem">Проблемы</option>
        </select></label>
      <label className="field" htmlFor="my-feedback-status"><span>Статус</span>
        <select id="my-feedback-status" value={draft.processing_status} onChange={(event) => onDraft("processing_status", event.target.value)}>
          <option value="all">Все статусы</option><option value="new">Принято</option><option value="in_progress">В работе</option><option value="closed">Закрыто</option>
        </select></label>
      <div className="filter-actions"><button className="button button-secondary" type="submit">Применить фильтры</button>
        <button className="text-button" type="button" onClick={onReset}>Сбросить</button>
        <button className="text-button" type="button" disabled={loading} onClick={onRefresh}>Обновить список</button></div>
    </form>
    <div aria-busy={loading}>
      {loading && <p role="status">Загружаем обращения…</p>}
      {state.status === "error" && <div className="error-box" role="alert">
        <p>{authRequired ? "Войдите снова в подтверждённый аккаунт, чтобы увидеть свои обращения." : "Не удалось загрузить ваши обращения. Попробуйте ещё раз."}</p>
        <button className="button button-outline" type="button" onClick={authRequired ? onLogin : onRefresh}>{authRequired ? "Войти снова" : "Повторить"}</button>
      </div>}
      {data && <>
        <p role="status">Найдено: {data.total}. Страница {data.page}.</p>
        {data.items.length > 0 ? <ul className="my-feedback-list">{data.items.map((item) => <li className="profile-card" key={item.id}>
          <h2>Обращение № {item.id}</h2>
          <div className="my-feedback-meta"><span>{item.kind === "problem" ? "Проблема" : "Отзыв или предложение"}</span>
            <strong>Статус: {FEEDBACK_STATUS_LABELS[item.processing_status]}</strong>
            <time dateTime={item.created_at}>{dateLabel(item.created_at)}</time></div>
          {item.processing_updated_at && <p>Статус обновлён: <time dateTime={item.processing_updated_at}>{dateLabel(item.processing_updated_at)}</time></p>}
          <details><summary>Текст обращения</summary><p className="my-feedback-comment">{item.comment}</p></details>
          {item.input_attached && <p>К сообщению был приложен ввод запроса.</p>}
        </li>)}</ul> : <div className="library-empty">
          <h2>{data.total ? "На этой странице нет обращений" : "Обращений по этим условиям пока нет"}</h2>
          <p>Гостевые сообщения здесь не показываются. Записи, удалённые по сроку или лимиту хранения, тоже не появятся.</p>
          {applied.page > 1 && <button className="button button-outline" type="button" onClick={() => onPage(1)}>На первую страницу</button>}
        </div>}
        <nav className="my-feedback-pagination" aria-label="Страницы обращений">
          <button className="button button-outline" type="button" disabled={data.page <= 1} onClick={() => onPage(data.page - 1)}>Назад</button>
          <span>Страница {data.page}</span>
          <button className="button button-outline" type="button" disabled={data.page * data.page_size >= data.total} onClick={() => onPage(data.page + 1)}>Дальше</button>
        </nav>
      </>}
    </div>
  </section>;
}

export default function FeedbackReports({ token, onNew, onLogin }: {
  token: string; onNew: () => void; onLogin: (owner: string) => void;
}) {
  const router = useRouter(), params = useSearchParams();
  const applied = readFeedbackFilters(params), query = feedbackApiPath(applied);
  const { kind, processing_status, page } = applied;
  const [draft, setDraft] = useState(applied), [revision, setRevision] = useState(0);
  const [state, setState] = useState<StoredFeedbackState | null>(null);
  const scope = useRef({ token, query, revision }); scope.current = { token, query, revision };
  const alive = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { setDraft({ kind, processing_status, page }); }, [kind, processing_status, page, token]);
  useEffect(() => { if (token) document.getElementById("my-feedback-title")?.focus({ preventScroll: true }); }, [token]);
  useEffect(() => {
    if (!token) { setState(null); return; }
    const controller = new AbortController(); let active = true;
    const identity = { owner: token, query, revision };
    const requested = { kind, processing_status, page };
    const owned = () => active && !controller.signal.aborted && alive.current
      && scope.current.token === token && scope.current.query === query && scope.current.revision === revision;
    setState({ ...identity, status: "loading" });
    void api<unknown>(query, { signal: controller.signal }, token)
      .then((value) => owned() ? decodeFeedbackPage(value, requested) : null)
      .then((data) => { if (data && owned()) setState({ ...identity, status: "ready", data }); })
      .catch((caught) => { if (owned()) setState({ ...identity, status: "error", authRequired: caught instanceof ApiError && (caught.status === 401 || caught.status === 403) }); });
    return () => { active = false; controller.abort(); };
  }, [token, query, revision, kind, processing_status, page]);
  function current() {
    if (!alive.current || scope.current.token !== token || scope.current.query !== query || scope.current.revision !== revision) return false;
    try { return window.sessionStorage.getItem("smartbite-token") === token; } catch { return false; }
  }
  function navigate(filters: FeedbackFilters) {
    if (!current()) return;
    router.replace(feedbackPagePath(filters), { scroll: false });
  }
  function apply(event: FormEvent<HTMLFormElement>) { event.preventDefault(); navigate({ ...draft, page: 1 }); }
  return <FeedbackReportsView
    state={visibleFeedbackState(state, token, query, revision)} applied={applied} draft={draft}
    onDraft={(name, value) => { if (current()) setDraft((old) => readFeedbackFilters(new URLSearchParams({
      kind: name === "kind" ? value : old.kind,
      status: name === "processing_status" ? value : old.processing_status,
    }))); }}
    onApply={apply} onReset={() => navigate({ kind: "all", processing_status: "all", page: 1 })}
    onPage={(page) => navigate({ ...applied, page })}
    onRefresh={() => { if (current()) setRevision((value) => value + 1); }}
    onNew={() => { if (current()) onNew(); }} onLogin={() => { if (current()) onLogin(token); }}
  />;
}
