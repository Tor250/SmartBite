"use client";

import { FormEvent, useEffect, useId, useRef, useState } from "react";
import { api, ApiError } from "./api";
import {
  FEEDBACK_COMMENT_LIMIT, FeedbackContext, FeedbackKind, feedbackPayload, feedbackPreview, feedbackSnapshot,
} from "./feedback-data";

export type { FeedbackContext } from "./feedback-data";
export type FeedbackDialogProps = {
  onClose: () => void; token?: string; context?: FeedbackContext; initialKind?: FeedbackKind;
  onViewReports?: () => void;
};

function sendingError(caught: unknown): string {
  if (caught instanceof ApiError) {
    if (caught.status === 429) return "Слишком много обращений. Подождите немного и повторите отправку.";
    if (caught.status === 401) return "Сессия истекла. Закройте форму и войдите снова или отправьте обращение без входа.";
    if (caught.status === 413) return "Приложенный ввод слишком большой. Снимите галочку и повторите отправку.";
    if (caught.status === 422) return "Не удалось принять обращение. Проверьте комментарий и приложенный ввод.";
  }
  return "Не удалось подтвердить отправку. Комментарий и выбор вложения сохранены; попробуйте ещё раз.";
}

export default function FeedbackDialog({ onClose, token, context, initialKind = "feedback", onViewReports }: FeedbackDialogProps) {
  const id = "feedback-" + useId();
  const [snapshot] = useState(() => feedbackSnapshot(context));
  const [kind, setKind] = useState<FeedbackKind>(initialKind === "problem" ? "problem" : "feedback");
  const [comment, setComment] = useState("");
  const [attach, setAttach] = useState(false);
  const [pending, setPending] = useState(false);
  const [receipt, setReceipt] = useState<number | null>(null);
  const [error, setError] = useState("");
  const dialog = useRef<HTMLDialogElement | null>(null);
  const successClose = useRef<HTMLButtonElement | null>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  const restorePending = useRef(false);
  const alive = useRef(false);
  const closed = useRef(false);
  const accepted = useRef(false);
  const request = useRef<AbortController | null>(null);
  const initialToken = useRef(token);
  const currentToken = useRef(token);
  currentToken.current = token;
  const closeCallback = useRef(onClose);
  closeCallback.current = onClose;
  const reportsCallback = useRef(onViewReports);
  reportsCallback.current = onViewReports;
  const sameSession = token === initialToken.current;

  function restoreFocus() {
    if (!restorePending.current) return;
    restorePending.current = false;
    const target = previousFocus.current;
    previousFocus.current = null;
    const destination = target?.isConnected ? target : document.getElementById("workspace-main");
    if (destination?.isConnected && typeof destination.focus === "function") destination.focus();
  }

  function closeDialog() {
    if (closed.current || !alive.current) return;
    closed.current = true;
    alive.current = false;
    request.current?.abort();
    request.current = null;
    if (dialog.current?.open) dialog.current.close();
    restoreFocus();
    closeCallback.current();
  }

  function viewReports() {
    if (!alive.current || closed.current || !accepted.current || receipt === null || request.current
      || !currentToken.current || currentToken.current !== initialToken.current || !reportsCallback.current) return;
    const navigate = reportsCallback.current;
    closeDialog();
    navigate();
  }

  useEffect(() => {
    alive.current = true;
    closed.current = false;
    previousFocus.current = document.activeElement as HTMLElement | null;
    restorePending.current = true;
    const element = dialog.current;
    if (element && !element.open) element.showModal();
    return () => {
      alive.current = false;
      closed.current = true;
      request.current?.abort();
      request.current = null;
      if (element?.open) element.close();
      restoreFocus();
    };
  }, []);
  useEffect(() => {
    if (token !== initialToken.current) closeDialog();
  }, [token]);
  useEffect(() => {
    if (receipt !== null && alive.current && !closed.current) successClose.current?.focus();
  }, [receipt]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!alive.current || closed.current || request.current || accepted.current
      || currentToken.current !== initialToken.current) return;
    let body;
    try { body = feedbackPayload(kind, comment, attach, snapshot); }
    catch (caught) { setError(caught instanceof Error ? caught.message : "Проверьте комментарий."); return; }
    const controller = new AbortController();
    const owner = currentToken.current;
    request.current = controller;
    const current = () => alive.current && !closed.current && !controller.signal.aborted
      && request.current === controller && currentToken.current === owner;
    setError(""); setPending(true);
    try {
      const result = await api<{ id: number; status: "received" }>("/api/feedback", {
        method: "POST", body: JSON.stringify(body), signal: controller.signal,
      }, owner);
      if (!current()) return;
      if (!Number.isSafeInteger(result?.id) || result.id <= 0 || result.status !== "received")
        throw new Error("Некорректное подтверждение обращения.");
      accepted.current = true;
      setReceipt(result.id);
    } catch (caught) {
      if (current()) setError(sendingError(caught));
    } finally {
      if (current()) { request.current = null; setPending(false); }
    }
  }

  return <dialog ref={dialog} className="feedback-dialog" aria-modal="true"
    aria-labelledby={id + "-title"} aria-describedby={id + "-note"}
    onCancel={(event) => { event.preventDefault(); closeDialog(); }}
    onClose={() => { if (!dialog.current?.open) closeDialog(); }}>
    <div className="feedback-header">
      <h2 id={id + "-title"}>Обратная связь</h2>
      <button className="text-button feedback-close" type="button" onClick={closeDialog}
        aria-label="Закрыть форму обратной связи">Закрыть</button>
    </div>
    <p className="feedback-note" id={id + "-note"}>Обращение сохраняется оператору. Технический журнал запросов хранится отдельно до 7 дней.</p>
    {!sameSession ? <p role="status">Закрываем форму после смены аккаунта…</p> : receipt !== null ? <div className="feedback-success" role="status">
      <p>Обращение № {receipt} принято. Спасибо за обратную связь.</p>
      <button ref={successClose} type="button" className="button button-primary" onClick={closeDialog}>Готово</button>
      {token && onViewReports && <button type="button" className="button button-outline" disabled={pending} onClick={viewReports}>Мои обращения</button>}
    </div> : <form onSubmit={submit} aria-busy={pending}>
      <fieldset className="feedback-kind" disabled={pending}>
        <legend>Тип обращения</legend>
        <label><input type="radio" name={id + "-kind"} value="feedback" checked={kind === "feedback"}
          onChange={() => { if (!request.current) setKind("feedback"); }} />Отзыв или предложение</label>
        <label><input type="radio" name={id + "-kind"} value="problem" checked={kind === "problem"}
          onChange={() => { if (!request.current) setKind("problem"); }} />Сообщить о проблеме</label>
      </fieldset>
      <label className="field feedback-comment" htmlFor={id + "-comment"}><span>Комментарий</span>
        <textarea id={id + "-comment"} value={comment} autoFocus required rows={6}
          maxLength={FEEDBACK_COMMENT_LIMIT} disabled={pending} aria-describedby={id + "-count"}
          onChange={(event) => { if (!request.current) setComment(event.target.value); }} />
        <small id={id + "-count"}>{comment.length}/{FEEDBACK_COMMENT_LIMIT}</small>
      </label>
      <section className="feedback-attachment" aria-labelledby={id + "-input-title"}>
        <h3 id={id + "-input-title"}>Ввод и параметры запроса</h3>
        {snapshot.input ? <>
          <label><input type="checkbox" checked={attach} disabled={pending}
            onChange={(event) => { if (!request.current) setAttach(event.target.checked); }} />Прикрепить ввод последнего запроса</label>
          <p className="feedback-note">Почта, профиль и пароли автоматически не прикладываются. Проверьте содержимое перед отправкой.</p>
          {attach && <dl className="feedback-preview" tabIndex={0} aria-label="Ввод, который будет приложен">
            {feedbackPreview(snapshot.input).map((row) => <div key={row.label}>
              <dt>{row.label}</dt><dd>{row.value}</dd>
            </div>)}
          </dl>}
        </> : <p className="feedback-note">Нет ввода последнего запроса для приложения.</p>}
        {snapshot.requestId && <p className="feedback-note">К обращению добавится код последнего запроса: <code>{snapshot.requestId}</code>.</p>}
      </section>
      {error && <p className="feedback-error" role="alert">{error}</p>}
      <div className="feedback-actions">
        <button type="submit" className="button button-primary"
          disabled={pending || !comment.trim() || comment.trim().length > FEEDBACK_COMMENT_LIMIT}>
          {pending ? "Отправляем…" : "Отправить"}</button>
        <button type="button" className="button button-outline" onClick={closeDialog}>Отмена</button>
      </div>
    </form>}
  </dialog>;
}
