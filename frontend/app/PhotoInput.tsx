"use client";

import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { frame, mergedProducts, prepare } from "./photo-input";

import { asPack, packFields, packKeys, packText, type PackNumbers } from "./photo-label";

type Props = { labelEnabled?: boolean; token: string; current: () => boolean } & (
  | { products: string; onChange: (value: string) => void; onLabel?: never }
  | { products?: never; onChange?: never; onLabel: (value: string) => void }
);

function Preview({ pixels }: { pixels: ImageData }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    ref.current?.getContext("2d")?.putImageData(pixels, 0, 0);
  }, [pixels]);
  return <canvas aria-label="Снимок для распознавания" role="img" width={pixels.width} height={pixels.height} ref={ref} />;
}

export default function PhotoInput({ labelEnabled, token, current, products, onChange, onLabel }: Props) {
  const [label, setLabel] = useState(false);
  const [numbers, setNumbers] = useState<PackNumbers | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const line = numbers && packText(numbers);
  const [open, setOpen] = useState(false);
  const [pixels, setPixels] = useState<ImageData | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");
  const flight = useRef<AbortController | null>(null);
  useEffect(() => () => flight.current?.abort(), []);

  function close(message = "") {
    flight.current?.abort();
    flight.current = null;
    setPixels(null);
    setDraft(null);
    setBusy("");
    setLabel(false); setNumbers(null); setConfirmed(false);
    setNotice(message);
    setOpen(false);
  }

  async function choose(file?: File) {
    if (!file || flight.current) return;
    const job = new AbortController();
    flight.current = job;
    setPixels(null);
    setDraft(null);
    setNotice("");
    setNumbers(null); setConfirmed(false);
    setBusy("Подготавливаем фото…");
    try {
      const image = await prepare(file, job.signal);
      if (!job.signal.aborted && stillHere()) setPixels(image);
    } catch {
      if (!job.signal.aborted && stillHere()) setNotice("Не получилось открыть фото. Выберите JPEG или PNG до 10 МБ и 24 Мп.");
    } finally {
      if (flight.current === job) { flight.current = null; setBusy(""); }
    }
  }

  function stillHere() {
    if (current()) return true;
    close("Сессия изменилась. Откройте подбор заново.");
    return false;
  }

  async function recognize() {
    if (!pixels || flight.current || !stillHere() || (label && !labelEnabled) || (onLabel && !label)) return;
    const job = new AbortController();
    flight.current = job;
    setNotice("");
    setBusy(label ? "Читаем этикетку…" : "Распознаём продукты…");
    try {
      const result = await api<{ products?: string[]; facts?: unknown }>(label ? "/api/nutrition/label-photo" : "/api/products/photo", {
        method: "POST", signal: job.signal, headers: { "Content-Type": "application/octet-stream" },
        body: frame(pixels.width, pixels.height, pixels.data),
      }, token);
      if (job.signal.aborted || !stillHere()) return;
      if (label) {
        const values = asPack(result.facts);
        if (!values) setNotice("Не удалось прочитать одну колонку на 100 г. Снимите её крупнее.");
        else setNumbers(values);
        return;
      }
      if (!Array.isArray(result.products) || result.products.length > 24 ||
        !result.products.every(s => typeof s === "string" && s.length > 0 && s.length <= 64)) throw new Error();
      setDraft(result.products.join(", "));
      if (!result.products.length) setNotice("Не разобрали продукты. Впишите их сами или выберите другое фото.");
    } catch (error) {
      if (job.signal.aborted || !stillHere()) return;
      setNotice(error instanceof ApiError && error.status === 429 ? error.message :
        label ? "Не удалось прочитать этикетку. Можно выбрать другой снимок." :
        "Не удалось распознать продукты. Можно выбрать другое фото или вписать их вручную.");
    } finally {
      if (flight.current === job) { flight.current = null; setBusy(""); }
    }
  }

  const merged = mergedProducts(products ?? "", draft || "");
  return <div className="photo-input">
    {!open ? <>{!onLabel && <button className="text-button" type="button" onClick={() => { setOpen(true); setNotice(""); }}>
      Добавить по фото
    </button>}
      {labelEnabled && <button className="text-button" type="button" onClick={() => {
        setLabel(true); setOpen(true); setNotice("");
      }}>Прочитать этикетку</button>}
    </> : <section aria-label={label ? "Этикетка на фото" : "Продукты на фото"}>
      <div className="photo-input-head"><strong>{label ? "КБЖУ с упаковки" : "Что на полке?"}</strong>
        <button type="button" className="text-button" onClick={() => close()}>Отменить</button>
      </div>
      <p>{label ? "Снимите одну колонку на 100 г без личных данных. Не используйте чеки." : "Выберите фото продуктов без людей, документов и личных данных."} Только по кнопке ниже уменьшенная копия отправится в Google Gemini. SmartBite снимок не сохраняет.</p>
      <label className="field"><span>{pixels ? "Выбрать другое фото" : label ? "Этикетка · JPEG или PNG до 10 МБ" : "Фото продуктов · JPEG или PNG до 10 МБ"}</span>
        <input type="file" accept="image/jpeg,image/png" disabled={!!busy}
          onChange={event => {
            const file = event.target.files?.[0];
            event.target.value = "";
            void choose(file);
          }} />
      </label>
      {pixels && <Preview pixels={pixels} />}
      {pixels && draft === null && !numbers && <button className="button button-secondary" type="button" disabled={!!busy}
        onClick={() => void recognize()}>Отправить в Gemini и распознать</button>}
      {numbers && label && labelEnabled && <>
        <p>Проверьте цифры и единицы по упаковке. Пустое поле означает, что число не прочитано. Эти значения не попадут в общий каталог.</p>
        <div className="nutrition-label-fields">{packKeys.map(k =>
          <label key={k} className="field"><span>{packFields[k]}</span>
            <input maxLength={8} inputMode="decimal" value={numbers[k]} placeholder="Уточните"
              onChange={event => {
                if (!stillHere()) return;
                setNumbers({ ...numbers, [k]: event.target.value });
                setConfirmed(false);
              }} />
          </label>)}</div>
        {!line && <p role="status">Нужны все четыре числа на 100 г. Проверьте сумму белков, жиров и углеводов: до 100 г.</p>}
        {line && onLabel && <button className="button button-secondary" type="button" onClick={() => {
          if (!stillHere()) return;
          onLabel(line);
          close();
        }}>Перенести для сверки</button>}
        {line && !onLabel && !confirmed && <button className="button button-secondary" type="button"
          onClick={() => { if (stillHere()) setConfirmed(true); }}>Сверил с упаковкой</button>}
        {line && !onLabel && confirmed && <label className="field">
          <span>Готово для копирования в свою этикетку</span>
          <textarea rows={2} readOnly value={line} onFocus={event => event.currentTarget.select()} />
        </label>}
      </>}
      {draft !== null && onChange && <>
        <label className="field"><span>Проверьте список и исправьте неточности</span>
          <textarea rows={2} maxLength={4000} value={draft} onChange={e => { setDraft(e.target.value); setNotice(""); }} />
          <small>Фото не подтверждает состав и отсутствие аллергенов. Укажите ограничения отдельно.</small>
        </label>
        {merged.error && draft.trim() && <p role="status">{merged.error}</p>}
        <button className="button button-secondary" type="button" disabled={!merged.value}
          onClick={() => {
            if (!merged.value || !stillHere()) return;
            onChange(merged.value);
            close("Добавлено продуктов: " + merged.count + ".");
          }}>Добавить к продуктам</button>
      </>}
    </section>}
    {(busy || notice) && <p role="status">{busy || notice}</p>}
  </div>;
}
