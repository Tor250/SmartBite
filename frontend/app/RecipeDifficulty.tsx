"use client";
import { useEffect, useState } from "react";
import { DIFFICULTY } from "./recipe-context";
import { Recipe, effectiveDifficulty } from "./recipe-library";

export default function RecipeDifficulty({ recipe, token, busy, onSave }: {
  recipe: Recipe; token: string; busy: boolean; onSave: (value: number | null) => Promise<void>;
}) {
  const [value, setValue] = useState(recipe.personal_difficulty == null ? "" : String(recipe.personal_difficulty));
  const [error, setError] = useState("");
  useEffect(() => {
    setValue(recipe.personal_difficulty == null ? "" : String(recipe.personal_difficulty));
    setError("");
  }, [recipe.id, recipe.personal_difficulty, recipe.estimated_difficulty]);
  const effective = effectiveDifficulty(recipe);
  const original = recipe.estimated_difficulty;
  async function save() {
    setError("");
    try { await onSave(value ? Number(value) : null); }
    catch (caught) { setError(caught instanceof Error ? caught.message : "Не удалось сохранить сложность."); }
  }
  return <section className="recipe-difficulty" aria-label="Сложность рецепта">
    <p><strong>Сложность: {effective == null ? "без оценки" : DIFFICULTY[effective - 1]}</strong>{recipe.personal_difficulty != null ? " · ваша оценка" : " · приблизительная оценка рецепта"}</p>
    {recipe.personal_difficulty != null && <small>Исходная оценка: {original == null ? "не указана" : DIFFICULTY[original - 1] + " (приблизительно)"}.</small>}
    {token && recipe.id ? <div className="difficulty-controls"><label className="field"><span>Моя оценка сложности</span><select value={value} disabled={busy} onChange={(event) => setValue(event.target.value)}><option value="">Использовать исходную оценку</option>{DIFFICULTY.map((label, index) => <option key={label} value={index + 1}>{index + 1} — {label}</option>)}</select></label><button className="button button-outline" type="button" disabled={busy || value === (recipe.personal_difficulty == null ? "" : String(recipe.personal_difficulty))} onClick={save}>Сохранить для себя</button><small>Меняется только ваша оценка и фильтрация в вашей библиотеке.</small></div> : <small>Сохраните рецепт в аккаунте, чтобы изменить сложность для себя.</small>}
    {error && <p className="error-box" role="alert">{error}</p>}
  </section>;
}
