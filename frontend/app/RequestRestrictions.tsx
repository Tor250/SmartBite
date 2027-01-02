import type { ReactNode } from "react";
import ExclusionPreview from "./ExclusionPreview";

type Props = {
  value: string;
  onChange: (value: string) => void;
  id?: string;
  embedded?: boolean;
  children?: ReactNode;
  previewValues?: string[];
  scope?: string;
  active?: boolean;
};

export default function RequestRestrictions({ value, onChange, id = "request-exclusions", embedded = false, children,
  previewValues, scope = "request", active = true }: Props) {
  const fields = <>
    {children}
    <label className="field" htmlFor={id}><span>Что не добавлять в этот рецепт</span><textarea
      id={id} rows={1} value={value} onChange={(event) => onChange(event.target.value)}
      maxLength={1000} placeholder="Например: огурцы, лук, кинза"
    /><small>Дополните запреты из профиля через запятую или с новой строки. «Орехи» исключат и арахис. Можно указать только нужные виды, например «миндаль и кешью».</small></label>
    <ExclusionPreview values={previewValues ?? [value]} scope={scope} disabled={!active} />
    <p><a href="/help#food-exclusions" target="_blank" rel="noopener noreferrer">Какие пищевые исключения поддерживаются? (новая вкладка)</a></p>
  </>;
  if (embedded) return <div className="edition-restriction-fields">{fields}</div>;
  return <details className="nutrition-details request-restrictions">
    <summary>Аллергии и ограничения <span>{value.trim() ? "указаны" : "необязательно"}</span></summary>
    {fields}
  </details>;
}
