export type Step = { instruction: string; duration_minutes: number | null };
export type Timer = { step: number; end: number | null; left: number };

export function seconds(step: Step) {
  const value = step.duration_minutes;
  return value && value > 0 && Number.isSafeInteger(value * 60) ? value * 60 : 0;
}

export function remaining(timer: Timer, now: number) {
  return timer.end === null ? timer.left : Math.max(0, Math.ceil((timer.end - now) / 1000));
}

export function start(step: number, duration: number, now: number): Timer {
  return { step, left: duration, end: now + duration * 1000 };
}

export function toggle(timer: Timer, now: number): Timer {
  const left = remaining(timer, now);
  if (!left) return timer;
  return timer.end === null ? start(timer.step, left, now) : { step: timer.step, end: null, left };
}

export function stamp(value: number) {
  return [Math.floor(value / 60), value % 60].map(n => String(n).padStart(2, "0")).join(":");
}
