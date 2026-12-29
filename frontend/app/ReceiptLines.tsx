"use client";

import { useState } from "react";
import type { PriceRow } from "./purchase-budget";
import { readReceipt, selection, type ReceiptLine } from "./receipt-lines";

type Values = { prices: PriceRow[]; stock: string };
type Props = Values & { pricing: boolean; onApply: (value: Values) => void };

export default function ReceiptLines({ prices, stock, pricing, onApply }: Props) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<ReceiptLine[]>([]);
  const [note, setNote] = useState("");
  const draft = selection(rows, stock, prices, pricing);
  function close() { setRows([]); setNote(""); setOpen(false); }

  return <div className="receipt-lines">
    <button className="text-button" type="button" aria-expanded={open}
      onClick={() => open ? close() : setOpen(true)}>
      {open ? "Отменить вставку" : pricing ? "Вставить цены из чека" : "Добавить продукты из чека"}
    </button>
    {open && <>
      <p>Скопируйте только товарные строки из чека. По одной упаковке в строке, например «Рис 800 г 99,90 ₽». Не вставляйте личные данные. Разбор на этом устройстве.</p>
      <label className="field"><span>Вставьте скопированные строки</span>
        <textarea value="" rows={2} placeholder="Вставить из буфера обмена" autoComplete="off" spellCheck={false}
          onChange={() => setNote("Скопируйте строки и выберите «Вставить». Вручную можно заполнить основную форму.")}
          onPaste={event => {
            event.preventDefault();
            const fragment = readReceipt(event.clipboardData.getData("text/plain"));
            setRows(fragment?.rows || []);
            setNote(!fragment ? "Вставьте до 60 строк и 5000 знаков."
              : !fragment.rows.length ? "Не нашли подходящих строк. Проверьте формат или введите вручную."
              : "Распознано: " + fragment.rows.length + ". Пропущено: " + fragment.skipped + ".");
          }} />
      </label>
      {note && <span role="status">{note}</span>}
      {rows.length > 0 && <>
        <p>Отметьте нужные строки. Уточните названия и проверьте цену за одну упаковку. {pricing
          ? "Проверьте актуальность: выбранные цены получит генератор при подборе."
          : "В запас попадут только названия."}</p>
        {rows.map((row,i) => <div className="receipt-row" key={i}>
          <label><input type="checkbox" checked={row.selected}
            onChange={() => setRows(rows.map((r,j) => i === j ? {...r,selected:!r.selected} : r))} />
            <span>{row.size} {row.unit} · {row.price} ₽</span></label>
          <input type="text" aria-label={"Название товара " + (i+1)} maxLength={60}
            value={row.name} onChange={event => {
              const name = event.target.value;
              setRows(rows.map((r,j) => i === j ? {...r,name} : r));
            }} />
        </div>)}
        {!draft && rows.some(r => r.selected) && <p role="status">Уточните названия без запятых и повторов. Проверьте, помещаются ли новые позиции в список.</p>}
        <button className="button button-outline" disabled={!draft} type="button"
          onClick={() => { if (draft) { onApply(draft); close(); } }}>
          {pricing ? "Перенести цены" : "Перенести в запас"}
        </button>
      </>}
    </>}
  </div>;
}
