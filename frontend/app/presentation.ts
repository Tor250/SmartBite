export type PresentationSurface = {
  isVisible: () => boolean;
  requestFrame: (callback: () => void) => number;
  cancelFrame: (id: number) => void;
  onVisibility: (callback: () => void) => () => void;
};

// Подтверждение после двух кадров; уход со страницы отменяет ещё не отправленное событие.
export function afterVisiblePaint(surface: PresentationSurface, send: () => Promise<unknown>): () => void {
  let stopped = false, sent = false;
  let first: number | null = null, second: number | null = null;
  function schedule() {
    if (stopped || sent || first != null || second != null || !surface.isVisible()) return;
    first = surface.requestFrame(() => {
      first = null;
      second = surface.requestFrame(() => {
        second = null;
        if (stopped || sent || !surface.isVisible()) return;
        sent = true;
        void Promise.resolve().then(() => !stopped && send()).catch(() => undefined);
      });
    });
  }
  const unsubscribe = surface.onVisibility(schedule);
  schedule();
  return () => {
    stopped = true;
    if (first != null) surface.cancelFrame(first);
    if (second != null) surface.cancelFrame(second);
    unsubscribe();
  };
}
