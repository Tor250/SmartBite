"use client";

import { useId, useRef, useState } from "react";
import ShoppingCost from "./ShoppingCost";
import { stockBalance, initialMarks, shoppingText, type Ingredient } from "./shopping-list";

type Props = {
  ingredients: readonly Ingredient[];
  missing?: readonly string[];
  incomplete?: boolean;
  initialStock?: Record<number, string>;
};

export default function RecipeIngredients({ ingredients, missing, incomplete, initialStock = {} }: Props) {
  const panelId = useId();
  const [open, setOpen] = useState<boolean | null>(null);
  const defaults = initialMarks(ingredients, missing);
  const [overrides, setOverrides] = useState<boolean[] | null>(null);
  const marks = overrides ?? defaults;
  const [copy, setCopy] = useState<"idle" | "pending" | "done" | "manual">("idle");
  const revision = useRef(0);
  const [available, setAvailable] = useState<Record<number, string>>(() => ({ ...initialStock }));
  const [countStock, setCountStock] = useState(() => Object.keys(initialStock).length > 0);
  const [sharing, setSharing] = useState(false);
  const balance = stockBalance(ingredients, marks, available);
  const need = balance.map(b => b.item);
  const covered = balance.map(b => b.covered);
  const remaining = covered.filter(mark => !mark).length;
  const invalid = balance.some(b => b.invalid);
  const summary = invalid ? "Проверьте количество дома" : remaining ? `Осталось купить: ${remaining}` : "Всё есть";
  const listText = shoppingText(need, covered);
  const showReset = overrides && defaults.some(Boolean);

  function clearCopy() {
    revision.current++;
    setCopy("idle"); setSharing(false);
  }

  function update(next: boolean[]) {
    clearCopy();
    setAvailable({});
    setOverrides(next.every((mark, i) => mark === defaults[i]) ? null : next);
  }

  function toggle(index: number) {
    clearCopy();
    setAvailable(prev => ({ ...prev, [index]: "" }));
    const next = marks.map((mark, i) => i === index ? !mark : mark);
    setOverrides(next.every((mark, i) => mark === defaults[i]) ? null : next);
  }

  async function shareList() {
    if (invalid || !remaining || sharing || copy === "pending") return;
    const request = ++revision.current;
    setCopy("idle"); setSharing(true);
    try {
      if (!navigator.share) { setCopy("manual"); return; }
      await navigator.share({ text: listText });
    } catch (error) {
      if (request === revision.current && (error as { name?: string } | null)?.name !== "AbortError") setCopy("manual");
    } finally {
      if (request === revision.current) setSharing(false);
    }
  }

  async function copyList() {
    if (invalid || !remaining || sharing || copy === "pending") return;
    const request = ++revision.current;
    setCopy("pending");
    try {
      await navigator.clipboard.writeText(listText);
      if (request === revision.current) setCopy("done");
    } catch {
      if (request === revision.current) setCopy("manual");
    }
  }

  return <section className="recipe-section shopping" aria-labelledby="recipe-ingredients">
    <div className="shopping-heading">
      <h2 id="recipe-ingredients"><span aria-hidden="true">01</span> Ингредиенты</h2>
      <button className="shopping-toggle" type="button" aria-expanded={!!open} aria-controls={panelId}
        onClick={() => { clearCopy(); setOpen(value => !value); }}>
        <svg aria-hidden="true" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor"
          strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 9h18l-2 11H5L3 9ZM7 9l4-6m6 6-4-6M9 13v3m6-3v3" />
        </svg>
        Список покупок
        <span aria-hidden="true">{open ? "−" : "+"}</span>
      </button>
    </div>
    <div id={panelId} hidden={!open}>
      <p className="shopping-hint">Отметьте то, что уже есть дома или в корзине.{!overrides && missing && defaults.some(Boolean) && " Проверьте отметки по вашему запросу."}</p>
      <div className="shopping-tools">
        <strong role="status">{summary}</strong>
        {balance.some(b => b.inputUnit) && <button type="button" aria-expanded={countStock} onClick={() => {
          clearCopy(); setCountStock(!countStock);
        }}>{countStock ? "Скрыть количества" : "Часть уже дома"}</button>}
        {Object.values(available).some(Boolean) && <button type="button"
          onClick={() => { clearCopy(); setAvailable({}); }}>Сбросить количества</button>}
        {marks.some(Boolean) && <button type="button" onClick={() => update(marks.map(() => false))}>Снять все отметки</button>}
        {showReset && <button type="button" onClick={() => update(defaults)}>Вернуть как было</button>}
      </div>
    </div>
    {open && countStock && <p className="shopping-hint">Галочка означает, что есть всё. Для частичного запаса снимите её и укажите, сколько отложили для этой строки. Ложки и другие неточные меры отметьте вручную.</p>}
    <ul className="shopping-items">
      {ingredients.map(({ name, quantity }, index) => {
        const item = <><span>{name}</span>{quantity && <small>{quantity}</small>}</>;
        return <li key={index}>
          {open ? <label className={marks[index] ? "shopping-marked" : undefined}>
            <input type="checkbox" checked={marks[index]}
              onChange={() => toggle(index)} />
            {item}
          </label> : item}
          {open && !marks[index] && balance[index].inputUnit && (countStock || !!balance[index].note) && <div className="pantry-line">
            {(countStock || balance[index].invalid) && <label>
              <span>Дома, {balance[index].inputUnit}</span>
              <input aria-label={`Дома: ${name}, ${balance[index].inputUnit}`} inputMode="decimal" maxLength={12}
                placeholder="0" value={available[index] || ""} aria-invalid={balance[index].invalid}
                onChange={event => {
                  const value = event.target.value;
                  clearCopy(); setAvailable(prev => ({ ...prev, [index]: value }));
                }} />
            </label>}
            {balance[index].note && <small role="status">{balance[index].note}</small>}
          </div>}
        </li>;
      })}
    </ul>
    {!open && (overrides || Object.values(available).some(Boolean)) && <p className="shopping-hint">{summary}</p>}
    {!open && !overrides && !Object.values(available).some(Boolean) && !!missing?.length && <p className="shopping-hint">Можно докупить: {missing.join(", ")}</p>}
    {open && !invalid && remaining > 0 && <div className="shopping-export">
      <button type="button" className="button button-primary" disabled={copy === "pending" || sharing} onClick={copyList}>
        Скопировать список
      </button>
      <button type="button" className="button button-outline" disabled={sharing || copy === "pending"}
        onClick={shareList}>Поделиться списком</button>
      <span role="status">{copy === "done" ? "Список скопирован" : copy === "manual" ? "Выделите и скопируйте список вручную." : ""}</span>
      {copy === "manual" && <textarea readOnly aria-label="Список для копирования"
        rows={Math.min(remaining + 1, 7)} value={listText}
        onFocus={event => event.currentTarget.select()} />}
    </div>}
    {open !== null && <div hidden={!open || invalid}>
      <ShoppingCost ingredients={need} marks={covered} incomplete={incomplete} />
    </div>}
  </section>;
}
