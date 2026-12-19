"use client";

import { useEffect, useRef, type CSSProperties, type KeyboardEvent, type PointerEvent } from "react";

type Side = "minimum" | "maximum";
type Drag = { pointerId: number; owner: HTMLDivElement; side: Side | null };

export type DifficultyRangeProps = {
  minimum: number;
  maximum: number;
  onChange: (minimum: number, maximum: number) => void;
};

const scoreAt = (clientX: number, owner: HTMLDivElement): number | null => {
  const box = owner.getBoundingClientRect();
  if (!Number.isFinite(clientX) || !Number.isFinite(box.left) || !Number.isFinite(box.width) || box.width <= 0) return null;
  return Math.max(1, Math.min(5, 1 + (clientX - box.left) * 4 / box.width));
};

export default function DifficultyRange({ minimum, maximum, onChange }: DifficultyRangeProps) {
  // Новые props сразу доступны обработчикам после ошибки или повторного рендера.
  const current = useRef({ minimum, maximum, onChange });
  current.current = { minimum, maximum, onChange };
  const drag = useRef<Drag | null>(null);
  const lastSide = useRef<Side>("minimum");
  const minInput = useRef<HTMLInputElement>(null);
  const maxInput = useRef<HTMLInputElement>(null);

  const release = () => {
    const active = drag.current;
    drag.current = null;
    if (active) {
      try {
        if (active.owner.hasPointerCapture(active.pointerId)) active.owner.releasePointerCapture(active.pointerId);
      } catch {
        // При удалении узла браузер уже мог освободить захват.
      }
    }
  };

  useEffect(() => () => { release(); }, []);

  const focusSide = (side: Side) => {
    lastSide.current = side;
    const input = side === "minimum" ? minInput.current : maxInput.current;
    input?.focus({ preventScroll: true });
  };

  const change = (side: Side, raw: number) => {
    if (!Number.isFinite(raw)) return;
    const previous = current.current;
    const value = Math.max(1, Math.min(5, Math.round(raw)));
    const nextMinimum = side === "minimum" ? Math.min(value, previous.maximum) : previous.minimum;
    const nextMaximum = side === "maximum" ? Math.max(value, previous.minimum) : previous.maximum;
    if (nextMinimum === previous.minimum && nextMaximum === previous.maximum) return;
    // Последовательные события до рендера используют последнее отправленное положение.
    current.current = { ...previous, minimum: nextMinimum, maximum: nextMaximum };
    previous.onChange(nextMinimum, nextMaximum);
  };

  const move = (event: PointerEvent<HTMLDivElement>) => {
    const active = drag.current;
    if (!active || active.pointerId !== event.pointerId) return;
    const position = scoreAt(event.clientX, active.owner);
    if (position === null) return;
    const value = Math.round(position);
    if (active.side === null) {
      // Совпавшие бегунки раскрываются в сторону движения, включая крайние 1 и 5.
      if (value < current.current.minimum) active.side = "minimum";
      else if (value > current.current.maximum) active.side = "maximum";
      else return;
      focusSide(active.side);
    }
    event.preventDefault();
    change(active.side, value);
  };

  const begin = (event: PointerEvent<HTMLDivElement>) => {
    if (!event.isPrimary || event.button !== 0 || drag.current) return;
    const position = scoreAt(event.clientX, event.currentTarget);
    if (position === null) return;
    const values = current.current;
    const minDistance = Math.abs(position - values.minimum);
    const maxDistance = Math.abs(position - values.maximum);
    const side = values.minimum === values.maximum ? null
      : minDistance === maxDistance ? lastSide.current
      : minDistance < maxDistance ? "minimum" : "maximum";
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      return;
    }
    drag.current = { pointerId: event.pointerId, owner: event.currentTarget, side };
    event.preventDefault();
    focusSide(side ?? lastSide.current);
    move(event);
  };

  const end = (event: PointerEvent<HTMLDivElement>) => {
    if (drag.current?.pointerId !== event.pointerId) return;
    move(event);
    release();
  };

  const keyboard = (side: Side, event: KeyboardEvent<HTMLInputElement>) => {
    const value = current.current[side];
    const keys: Record<string, number> = {
      ArrowLeft: value - 1, ArrowDown: value - 1, PageDown: value - 1,
      ArrowRight: value + 1, ArrowUp: value + 1, PageUp: value + 1,
      Home: 1, End: 5,
    };
    const next = keys[event.key];
    if (next === undefined) return;
    event.preventDefault();
    lastSide.current = side;
    change(side, next);
  };

  return <div className="range-slider" role="group" aria-label="Диапазон сложности"
    style={{ "--range-start": ((minimum - 1) * 25) + "%", "--range-end": ((maximum - 1) * 25) + "%" } as CSSProperties}
    onPointerDown={begin} onPointerMove={move} onPointerUp={end}
    onPointerCancel={(event) => { if (drag.current?.pointerId === event.pointerId) release(); }}
    onLostPointerCapture={(event) => { if (drag.current?.pointerId === event.pointerId) drag.current = null; }}>
    <span className="range-track" aria-hidden="true" />
    <span className="range-selected" aria-hidden="true" />
    <input className="range-input-min" ref={minInput} aria-label="Минимальная сложность"
      aria-valuemin={1} aria-valuemax={maximum} aria-valuetext={minimum + " из 5"}
      type="range" min="1" max="5" step="1" value={minimum}
      onFocus={() => { lastSide.current = "minimum"; }}
      onKeyDown={(event) => keyboard("minimum", event)}
      onChange={(event) => change("minimum", Number(event.target.value))} />
    <input className="range-input-max" ref={maxInput} aria-label="Максимальная сложность"
      aria-valuemin={minimum} aria-valuemax={5} aria-valuetext={maximum + " из 5"}
      type="range" min="1" max="5" step="1" value={maximum}
      onFocus={() => { lastSide.current = "maximum"; }}
      onKeyDown={(event) => keyboard("maximum", event)}
      onChange={(event) => change("maximum", Number(event.target.value))} />
    <span className="range-thumb range-thumb-min" aria-hidden="true" />
    <span className="range-thumb range-thumb-max" aria-hidden="true" />
  </div>;
}
