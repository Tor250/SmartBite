"use client";

import { useEffect, useRef, useState } from "react";
import { remaining, seconds, stamp, start, toggle, type Step, type Timer } from "./step-clock";

function useScreen(active: boolean) {
  const [held, setHeld] = useState(false);
  useEffect(() => {
    if (!active || !navigator.wakeLock) return;
    let version = 0;
    let lock: WakeLockSentinel | undefined;
    function release() {
      version++;
      if (lock) void lock.release().catch(() => {});
      lock = undefined;
    }
    function sync() {
      release();
      setHeld(false);
      if (document.visibilityState !== "visible") return;
      const attempt = version;
      void navigator.wakeLock.request("screen").then(value => {
        if (version !== attempt) {
          void value.release().catch(() => {});
          return;
        }
        lock = value;
        setHeld(!value.released);
        value.addEventListener("release", () => { if (version === attempt) setHeld(false); }, { once: true });
      }).catch(() => {});
    }
    sync();
    document.addEventListener("visibilitychange", sync);
    return () => { release(); document.removeEventListener("visibilitychange", sync); };
  }, [active]);
  return active && held;
}

export default function CookingMode({ steps, title }: { steps: readonly Step[]; title: string }) {
  const modal = useRef<HTMLDialogElement>(null);
  const card = useRef<HTMLDivElement>(null);
  const [index, setIndex] = useState(0);
  const [open, setOpen] = useState(false);
  const [timer, setTimer] = useState<Timer | null>(null);
  const [now, setNow] = useState(0);
  const [awake, setAwake] = useState(false);
  const held = useScreen(open && awake);
  const left = timer ? remaining(timer, now) : 0;
  const running = !!timer && timer.end !== null && left > 0;
  useEffect(() => {
    if (!running) return;
    const tick = () => setNow(Date.now());
    const handle = window.setInterval(tick, 500);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(handle);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [running]);

  useEffect(() => {
    if (open && card.current) card.current.scrollTop = 0;
  }, [open, index]);

  const step = steps[index];
  if (!step) return null;
  const duration = seconds(step);
  const last = index === steps.length - 1;

  function show() {
    modal.current?.showModal();
    setOpen(true);
    setNow(Date.now());
  }

  return <div className="stove">
    <button className="button button-outline" type="button" aria-haspopup="dialog" onClick={show}>
      {index || timer ? "Продолжить готовить" : "У плиты"}{timer && (" · " + (left ? stamp(left) : "Время вышло"))}
    </button>
    <dialog ref={modal} className="stove-dialog" aria-label="У плиты" onClose={() => setOpen(false)}>
      {open && <div ref={card} className="stove-card">
        <header><span>{title}</span>
          <button type="button" className="text-button" onClick={() => modal.current?.close()}>К рецепту</button>
        </header>
        <progress value={index + 1} max={steps.length} aria-label="Ход приготовления" />
        <div aria-live="polite" aria-atomic="true">
          <strong>Шаг {index + 1} из {steps.length}{duration > 0 && " · " + step.duration_minutes + " мин"}</strong>
          <p className="stove-instruction">{step.instruction}</p>
        </div>
        {timer ? <div className="stove-clock">
          <div className="stove-row">
            <span role="timer">{stamp(left)}</span>
            {timer.step !== index ? <button className="text-button" type="button" onClick={() => setIndex(timer.step)}>
              К шагу {timer.step + 1}
            </button> : <strong>Таймер шага {timer.step + 1}</strong>}
          </div>
          <div className="stove-row">
            {left ? <button type="button" className="button button-outline" onClick={() => {
              const time = Date.now();
              setNow(time);
              setTimer(toggle(timer, time));
            }}>{running ? "Пауза" : "Продолжить"}</button> : <strong role="alert">Время вышло</strong>}
            <button type="button" className="text-button" onClick={() => setTimer(null)}>Сбросить таймер</button>
          </div>
        </div> : duration > 0 && <button className="button button-outline" type="button" onClick={() => {
          const time = Date.now();
          setNow(time);
          setTimer(start(index, duration, time));
        }}>Запустить таймер · {stamp(duration)}</button>}
        <div className="stove-row stove-nav">
          <button type="button" className="button button-outline" disabled={!index} onClick={() => setIndex(index - 1)}>Назад</button>
          <button type="button" className="button button-primary" onClick={() => {
            if (!last) return setIndex(index + 1);
            modal.current?.close();
            setIndex(0);
            setTimer(null);
          }}>{last ? (left ? "Завершить и остановить таймер" : "Готово") : "Дальше"}</button>
        </div>
        {"wakeLock" in navigator && <label><input type="checkbox" checked={awake}
          onChange={event => setAwake(event.currentTarget.checked)} /> Не гасить экран
          {awake && <span role="status">{held ? " · включено" : " · экран может погаснуть"}</span>}
        </label>}
        {timer && <small>Таймер работает только на странице, без звука. При выходе из рецепта он сбросится.</small>}
      </div>}
    </dialog>
  </div>;
}
