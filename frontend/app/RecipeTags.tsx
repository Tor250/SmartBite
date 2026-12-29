import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { TAGS, type Tag } from "./library-filters";

type Props = { token: string; recipeId: number; title: string; value: Tag[]; refresh: () => void };

export default function RecipeTags({ token, recipeId, title, value, refresh }: Props) {
  const [draft, setDraft] = useState<Tag[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  async function save(next: Tag[] | null) {
    if (request.current) return;
    const job = new AbortController();
    request.current = job;
    setError(""); setBusy(true);
    try {
      await api<void>("/api/recipes/" + recipeId + "/tags", {
        method: "PUT", signal: job.signal, body: JSON.stringify({ previous: value, tags: next }),
      }, token);
      if (!job.signal.aborted) refresh();
    } catch (caught) {
      if (!job.signal.aborted) setError(caught instanceof ApiError && caught.status === 409
        ? "Метки уже изменились в другой вкладке." : "Обновите список, чтобы проверить, сохранились ли метки.");
    } finally {
      if (!job.signal.aborted) { request.current = null; setBusy(false); }
    }
  }

  return <div className="recipe-tags">
    {draft === null ? <>
      {value.map(code => <span key={code}>{TAGS[code]}</span>)}
      <button type="button" className="text-button" aria-label={"Изменить метки: " + title}
        onClick={() => setDraft(value)}>{value.length ? "Метки" : "+ Метки"}</button>
    </> : <>
      <fieldset disabled={busy}>
        <legend>Метки · {title}</legend>
        <p>Подсказки по названию и времени можно менять. Метки видны только вам.</p>
        <div>{(Object.keys(TAGS) as Tag[]).map(code =>
          <button type="button" key={code} aria-pressed={draft.includes(code)}
            onClick={() => setDraft(draft.includes(code) ? draft.filter(t => t !== code) : [...draft, code])}>{TAGS[code]}</button>
        )}</div>
        <button type="button" className="button button-outline" onClick={() => void save(draft)}>Сохранить</button>
        <button type="button" className="text-button" onClick={() => void save(null)}>Вернуть подсказки</button>
        <button type="button" className="text-button" onClick={() => { setDraft(null); setError(""); }}>Отмена</button>
      </fieldset>
      {error && <p role="alert">{error} <button type="button" className="text-button" onClick={refresh}>Обновить</button></p>}
    </>}
  </div>;
}
