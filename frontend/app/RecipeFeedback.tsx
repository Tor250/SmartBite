"use client";

import { useId } from "react";

export const REVIEW_LIMIT = 1000;

export type RecipeFeedbackValues = {
  liked: boolean | null;
  suitable: boolean | null;
  tasteScore: number | null;
  clarityScore: number | null;
  review: string;
};

export type RecipeFeedbackProps = {
  values: RecipeFeedbackValues;
  onChange: (changes: Partial<RecipeFeedbackValues>) => void;
  onSave: () => void;
  onSignIn: () => void;
  authenticated: boolean;
  persistent: boolean;
  busy: boolean;
  saved: boolean;
};

const TASTE_LABELS = [
  "Совсем не понравилось", "Скорее не понравилось", "Нормально",
  "Понравилось", "Очень понравилось",
];
const CLARITY_LABELS = [
  "Непонятно", "Много вопросов", "Нужны отдельные уточнения",
  "Почти всё понятно", "Всё понятно",
];

function validScore(value: number | null): boolean {
  return value === null || (Number.isInteger(value) && value >= 1 && value <= 5);
}

export default function RecipeFeedback({
  values, onChange, onSave, onSignIn, authenticated, persistent, busy, saved,
}: RecipeFeedbackProps) {
  const id = "recipe-feedback-" + useId();
  const valid = validScore(values.tasteScore) && validScore(values.clarityScore)
    && (values.liked === null || typeof values.liked === "boolean")
    && (values.suitable === null || typeof values.suitable === "boolean")
    && values.review.length <= REVIEW_LIMIT;
  const hasFeedback = values.liked !== null || values.suitable !== null
    || values.tasteScore !== null || values.clarityScore !== null || Boolean(values.review.trim());
  const canSave = authenticated && persistent && valid && hasFeedback && !busy && !saved;
  const update = (changes: Partial<RecipeFeedbackValues>) => {
    if (!busy) onChange(changes);
  };
  const changeScore = (field: "tasteScore" | "clarityScore", raw: string) => {
    const score = raw === "" ? null : Number(raw);
    if (validScore(score)) update({ [field]: score });
  };

  return <section className="feedback-box" aria-labelledby={id + "-heading"} aria-busy={busy}>
    <div className="feedback-heading"><div>
      <p className="section-overline">ВАШЕ МНЕНИЕ</p>
      <h3 id={id + "-heading"}>Как вам рецепт?</h3>
    </div></div>
    <p className="recipe-footnote" id={id + "-intro"}>Можно заполнить любой пункт: оценку, впечатление или комментарий.</p>

    <div className="rating-row">
      {([
        ["liked", "Понравилась идея блюда?"],
        ["suitable", "Подходит мне"],
      ] as const).map(([field, title]) => <div key={field} role="group"
        aria-labelledby={id + "-" + field} aria-describedby={id + "-" + field + "-hint"}>
        <span id={id + "-" + field}>{title}</span>
        <div className="choice-buttons" style={{ flexWrap: "wrap" }}>
          {([[true, "Да"], [false, "Нет"], [null, "Не оценивать"]] as const).map(([value, label]) =>
            <button type="button" key={label} className={values[field] === value ? "choice active" : "choice"}
              aria-label={title + ": " + label} aria-pressed={values[field] === value}
              disabled={busy} onClick={() => update({ [field]: value })}>{label}</button>)}
        </div>
        <p className="recipe-footnote" id={id + "-" + field + "-hint"}>
          {field === "liked" ? "Общее впечатление от рецепта, даже если ещё не готовили."
            : "Оцените удобство по продуктам, времени и условиям. Медицинскую безопасность эта отметка не подтверждает."}
        </p>
      </div>)}
    </div>

    <div className="score-fields" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 220px), 1fr))" }}>
      {([
        ["tasteScore", "Вкус после приготовления", TASTE_LABELS,
          "Оцените вкус, когда приготовите блюдо. Пока можно оставить «Не оценивал(а)»."],
        ["clarityScore", "Понятность шагов", CLARITY_LABELS,
          "Можно оценить по тексту, до приготовления."],
      ] as const).map(([field, title, labels, hint]) => <div className="field" key={field} style={{ minWidth: 0 }}>
        <label htmlFor={id + "-" + field}>{title}</label>
        <select id={id + "-" + field} value={values[field] ?? ""} disabled={busy}
          aria-describedby={id + "-" + field + "-hint"} style={{ minWidth: 0, width: "100%" }}
          onChange={(event) => changeScore(field, event.target.value)}>
          <option value="">Не оценивал(а)</option>
          {labels.map((label, index) => <option value={index + 1} key={label}>{index + 1} — {label}</option>)}
        </select>
        <small id={id + "-" + field + "-hint"}>{hint}</small>
      </div>)}
    </div>

    <label className="field review-field" htmlFor={id + "-review"}>
      <span>Что стоит знать о рецепте? <em>необязательно</em></span>
      <textarea id={id + "-review"} rows={3} value={values.review} maxLength={REVIEW_LIMIT}
        disabled={busy} aria-describedby={id + "-review-hint " + id + "-review-count"}
        onChange={(event) => update({ review: event.target.value })}
        placeholder="Например: рис готовился дольше; получилось две порции; в третьем шаге неясно, сколько добавить воды." />
      <small id={id + "-review-hint"}>Полезны детали о времени, порциях, заменах продуктов или непонятном шаге.</small>
      <small id={id + "-review-count"}>{values.review.length}/{REVIEW_LIMIT}</small>
    </label>

    {authenticated && persistent ? <>
      <button className="button button-secondary" type="button"
        disabled={!canSave} aria-describedby={id + "-intro"}
        onClick={() => { if (canSave) onSave(); }}>
        {busy ? "Подождите…" : saved ? "Отзыв сохранён ✓" : "Сохранить отзыв"}
      </button>
      {saved && <p className="recipe-footnote" role="status">Отзыв сохранён у этого рецепта. Любой пункт можно изменить.</p>}
    </> : authenticated ? <p className="login-prompt">
      Сначала сохраните рецепт в книгу, затем можно будет сохранить оценку и отзыв.
    </p> : <p className="login-prompt">
      <button className="text-button" type="button" disabled={busy}
        onClick={() => { if (!busy) onSignIn(); }}>Войти</button>, чтобы сохранить оценку и отзыв.
    </p>}
  </section>;
}
