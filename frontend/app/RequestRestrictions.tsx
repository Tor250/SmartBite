import type { ReactNode } from "react";

type Props = {
  value: string;
  onChange: (value: string) => void;
  id?: string;
  embedded?: boolean;
  children?: ReactNode;
};

export default function RequestRestrictions({ value, onChange, id = "request-exclusions", embedded = false, children }: Props) {
  const fields = <>
    {children}
    <p>Если есть пищевые ограничения, укажите продукты, которые нужно исключить. Они дополнят ограничения профиля.</p>
    <label className="field" htmlFor={id}><span>Исключить продукты</span><textarea
      id={id} value={value} onChange={(event) => onChange(event.target.value)}
      maxLength={1000} rows={2} placeholder="Например: молоко, арахис"
    /><small>Разделяйте названия запятыми или переносами строк.</small></label>
    <p><a href="/help#food-exclusions" target="_blank" rel="noopener noreferrer">Какие пищевые исключения поддерживаются? (новая вкладка)</a></p>
  </>;
  if (embedded) return <div className="edition-restriction-fields">{fields}</div>;
  return <details className="nutrition-details request-restrictions">
    <summary>Аллергии и ограничения <span>{value.trim() ? "указаны" : "необязательно"}</span></summary>
    {fields}
  </details>;
}
