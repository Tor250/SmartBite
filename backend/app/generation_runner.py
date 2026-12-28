"""Выполнение блокирующих генераторов с ограничением времени и параллельности."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, copy_context
from threading import BoundedSemaphore, Event
from time import monotonic
from typing import Callable, TypeVar


T = TypeVar("T")
DEFAULT_GENERATION_TIMEOUT_SECONDS = 30


class GenerationBusy(RuntimeError):
    """Все слоты генератора заняты; запрос не поставлен в очередь."""


class GenerationTimedOut(TimeoutError):
    """Генератор превысил общий лимит времени запроса."""


# Отдельный сигнал у каждого вызова. Работающий поток нельзя прервать,
# но после отмены ожидания он не должен начинать следующую попытку.
_window: ContextVar[tuple[float, Event] | None] = ContextVar("recipe_window", default=None)


def remaining_generation_seconds() -> float:
    window = _window.get()
    if window is None:
        return float("inf")
    deadline, cancelled = window
    return 0.0 if cancelled.is_set() else max(0.0, deadline - monotonic())


class GenerationRunner:
    def __init__(self, max_concurrent: int = 4, timeout_seconds: float = DEFAULT_GENERATION_TIMEOUT_SECONDS):
        if max_concurrent < 1 or timeout_seconds <= 0:
            raise ValueError("Generator limits must be positive")
        self._slots = BoundedSemaphore(max_concurrent)
        self._executor = ThreadPoolExecutor(
            max_workers=max_concurrent,
            thread_name_prefix="smartbite-generator",
        )
        self._timeout_seconds = timeout_seconds

    def shutdown(self) -> None:
        self._executor.shutdown(wait=True)

    async def run(self, function: Callable[..., T], *args: object) -> T:
        if not self._slots.acquire(blocking=False):
            raise GenerationBusy

        deadline = monotonic() + self._timeout_seconds
        cancelled = Event()
        context = copy_context()
        context.run(_window.set, (deadline, cancelled))

        def invoke():
            if remaining_generation_seconds() <= 0:
                raise GenerationTimedOut
            result = function(*args)
            # Учитываем время завершения работы, а не следующего опроса asyncio.
            if monotonic() >= deadline:
                raise GenerationTimedOut
            return result

        try:
            future = self._executor.submit(context.run, invoke)
        except BaseException:
            self._slots.release()
            raise

        # После тайм-аута вызывающий код не может остановить работающий поток. Освобождаем
        # его слот только после завершения задачи, чтобы тайм-ауты не создавали скрытую очередь.
        future.add_done_callback(lambda _future: self._slots.release())
        try:
            while not future.done():
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise GenerationTimedOut
                # Опрос не привязывает общий исполнитель к одному циклу asyncio.
                await asyncio.sleep(min(0.01, remaining))
            return future.result()
        finally:
            cancelled.set()
