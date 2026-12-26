type Props = {
  value: string;
  onChange: (value: string) => void;
  id?: string;
};

export default function RequestRestrictions({ value, onChange, id = "request-exclusions" }: Props) {
  return <details className="nutrition-details request-restrictions">
    <summary>Аллергии и ограничения <span>{value.trim() ? "указаны" : "необязательно"}</span></summary>
    <p>Если есть пищевые ограничения, укажите продукты, которые нужно исключить. Они дополнят ограничения профиля.</p>
    <label className="field" htmlFor={id}><span>Исключить продукты</span><textarea
      id={id} value={value} onChange={(event) => onChange(event.target.value)}
      maxLength={1000} rows={2} placeholder="Например: молоко, арахис"
    /><small>Разделяйте названия запятыми или переносами строк.</small></label>
    <p><a href="/help#food-exclusions" target="_blank" rel="noopener noreferrer">Какие пищевые исключения поддерживаются? (новая вкладка)</a></p>
  </details>;
}
