"""Опциональный предел числа HTTP-попыток моделей в памяти одного процесса."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from math import ceil
from os import getenv
from threading import Lock
from time import monotonic

WINDOW = 24 * 60 * 60


class AttemptLimit(Exception):
    def __init__(self, seconds):
        self.retry_after = max(1, ceil(seconds))
        super().__init__("Достигнут предел обращений к модели.")


@dataclass(eq=False)
class _Bucket:
    owner: int | None
    stamps: deque = field(default_factory=deque)
    active: int = 0


class AttemptBudget:
    """Без ожидания. Квоту расходует попытка, в том числе неуспешная, но не отказ."""

    def __init__(self, total=None, per_account=None, clock=monotonic):
        if total is not None and not 1 <= total <= 100_000:
            raise ValueError("Нужен общий предел от 1 до 100000.")
        if per_account is not None and (total is None or not 1 <= per_account <= total):
            raise ValueError("Для лимита аккаунта нужен не меньший общий предел.")
        self.total = total
        self.per_account = per_account
        self.clock = clock
        self._lock = Lock()
        self._window = deque()
        self._accounts = {}
        self._current = ContextVar("smartbite_attempt_bucket", default=None)

    def _release_empty(self, bucket):
        if bucket.owner is not None and not bucket.stamps and not bucket.active:
            self._accounts.pop(bucket.owner, None)
            bucket.owner = None

    def _expire(self, now):
        while self._window and self._window[0][0] <= now - WINDOW:
            _, bucket = self._window.popleft()
            if bucket is not None:
                bucket.stamps.popleft()
                self._release_empty(bucket)

    @contextmanager
    def scope(self, owner):
        bucket = None
        if owner is not None and self.per_account is not None:
            with self._lock:
                self._expire(self.clock())
                bucket = self._accounts.setdefault(owner, _Bucket(owner))
                bucket.active += 1
        token = self._current.set(bucket)
        try:
            yield
        finally:
            self._current.reset(token)
            if bucket is not None:
                with self._lock:
                    bucket.active -= 1
                    self._release_empty(bucket)

    def forget(self, owner):
        # Общее число попыток не уменьшаем. Поздний ответ не вернёт привязку.
        with self._lock:
            bucket = self._accounts.pop(owner, None)
            if bucket is not None:
                bucket.owner = None

    def take(self):
        if self.total is None:
            return
        bucket = self._current.get()
        with self._lock:
            now = self.clock()
            self._expire(now)
            until = now
            if len(self._window) >= self.total:
                until = self._window[0][0] + WINDOW
            if bucket is not None and len(bucket.stamps) >= self.per_account:
                until = max(until, bucket.stamps[0] + WINDOW)
            if until > now:
                raise AttemptLimit(until - now)
            if bucket is not None:
                bucket.stamps.append(now)
            self._window.append((now, bucket))


def _limit(name):
    value = getenv(name, "").strip()
    if not value:
        return None
    if len(value) > 6 or not value.isascii() or not value.isdecimal():
        raise ValueError(f"{name}: укажите положительное целое число.")
    return int(value)


def configured_budget():
    return AttemptBudget(_limit("SMARTBITE_MODEL_ATTEMPTS_24H"), _limit("SMARTBITE_ACCOUNT_ATTEMPTS_24H"))


budget = configured_budget()
