"use client";

import { useEffect, useState } from "react";
import { makeCover, type Card, type Palette } from "./serving-card";

export default function ServingCard({ title, minutes, steps }: Card) {
  const [file, setFile] = useState<File | null>(null);
  const [palette, setPalette] = useState<Palette>("paper");
  const [image, setImage] = useState("");
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!file) return;
    const job = new AbortController();
    let local = "";
    void makeCover(file, { title, minutes, steps }, palette, job.signal).then(result => {
      if (!job.signal.aborted) {
        local = URL.createObjectURL(result);
        setImage(local);
      }
    }).catch(() => { if (!job.signal.aborted) setFailed(true); });
    return () => {
      job.abort();
      if (local) URL.revokeObjectURL(local);
    };
  }, [file, palette, title, minutes, steps]);

  function change(next: File | null) {
    setImage(""); setFailed(false); setFile(next);
  }
  return <div className="serving-card">
    <button className="text-button" type="button" aria-expanded={open}
      onClick={() => { change(null); setOpen(!open); }}>{open ? "Закрыть открытку" : "Открытка со своим фото"}</button>
    {open && <div className="serving-editor">
      <div>
        <strong>На моей кухне</strong>
        <p>Выберите фото готового блюда. Оно останется на устройстве. В открытку попадут название, время, если оно известно, и число шагов.</p>
        <label className="field">
          <span>JPEG или PNG · до 10 МБ и 24 Мп</span>
          <input type="file" accept="image/jpeg,image/png" onChange={event => {
            const next = event.target.files?.[0];
            event.target.value = "";
            if (next && next !== file) change(next);
          }} />
        </label>
        <div className="serving-swatches" role="group" aria-label="Цвет открытки">
          {(["paper","olive"] as const).map(colour => <button key={colour} type="button"
            aria-pressed={palette === colour} className="button button-outline" onClick={() => {
              if (palette === colour) return;
              setImage(""); setFailed(false); setPalette(colour);
            }}>{colour === "paper" ? "Сливочный" : "Хвоя"}</button>)}
        </div>
        {image && <a className="button button-primary" href={image} download="smartbite.jpg">Скачать JPEG</a>}
        {file && !image && <p role="status">{failed
          ? "Не удалось создать открытку. Выберите другое фото или попробуйте другой браузер."
          : "Готовим открытку…"}</p>}
      </div>
      {image && <img alt={"Открытка: " + title} src={image} width="1080" height="1350" />}
    </div>}
  </div>;
}
