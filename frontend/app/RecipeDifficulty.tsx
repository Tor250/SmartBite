"use client";
import { useEffect, useRef, useState } from "react";
import { DIFFICULTY } from "./recipe-context";
import { Recipe, effectiveDifficulty } from "./recipe-library";

export default function RecipeDifficulty({ recipe, token, busy, onSave }: {
  recipe: Recipe; token: string; busy: boolean; onSave: (value: number | null) => Promise<void>;
}) {
  const [value, setValue] = useState(recipe.personal_difficulty == null ? "" : String(recipe.personal_difficulty));
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const alive = useRef(false);
  const scope = useRef({ recipeId: recipe.id, token });
  if (scope.current.recipeId !== recipe.id || scope.current.token !== token) {
    scope.current = { recipeId: recipe.id, token };
  }
  const pending = useRef<typeof scope.current | null>(null);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);
  useEffect(() => {
    setValue(recipe.personal_difficulty == null ? "" : String(recipe.personal_difficulty));
  }, [recipe.id, token, recipe.personal_difficulty, recipe.estimated_difficulty]);
  useEffect(() => {
    setError(""); setMessage(""); setSaving(false);
  }, [recipe.id, token]);
  const effective = effectiveDifficulty(recipe);
  const original = recipe.estimated_difficulty;
  const identity = scope.current;
  async function save(next: string) {
    if (scope.current !== identity || !token || !recipe.id || busy || pending.current === identity
      || next === value || (next !== "" && !/^[1-5]$/.test(next))) return;
    const previous = recipe.personal_difficulty == null ? "" : String(recipe.personal_difficulty);
    pending.current = identity;
    setValue(next); setError(""); setMessage(""); setSaving(true);
    const current = () => alive.current && scope.current === identity;
    try {
      await onSave(next ? Number(next) : null);
      if (current()) setMessage(next ? "Ваша оценка сложности сохранена." : "Возвращена исходная оценка сложности.");
    } catch (caught) {
      if (current()) {
        setValue(previous);
        setError(caught instanceof Error ? caught.message : "Не удалось сохранить сложность. Попробуйте выбрать оценку ещё раз.");
      }
    } finally {
      if (pending.current === identity) pending.current = null;
      if (current()) setSaving(false);
    }
  }
  return <section className="recipe-difficulty" aria-label="Сложность рецепта" aria-busy={saving}>
    <p><strong>Сложность: {effective == null ? "без оценки" : DIFFICULTY[effective - 1]}</strong>{recipe.personal_difficulty != null ? " · ваша оценка" : " · приблизительная оценка рецепта"}</p>
    {recipe.personal_difficulty != null && <small>Исходная оценка: {original == null ? "не указана" : DIFFICULTY[original - 1] + " (приблизительно)"}.</small>}
    {token && recipe.id ? <div className="difficulty-controls"><label className="field"><span>Моя оценка сложности</span><select value={value} disabled={busy || saving} onChange={(event) => { void save(event.target.value); }}><option value="">Использовать исходную оценку</option>{DIFFICULTY.map((label, index) => <option key={label} value={index + 1}>{index + 1} — {label}</option>)}</select></label><small>Выбор сохраняется автоматически и меняет только вашу оценку и фильтрацию в вашей библиотеке.</small>{(saving || message) && <small role="status">{saving ? "Сохраняем оценку…" : message}</small>}</div> : <small>Сохраните рецепт в аккаунте, чтобы изменить сложность для себя.</small>}
    {error && <p className="error-box" role="alert">{error}</p>}
  </section>;
}
