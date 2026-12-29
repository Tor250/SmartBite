"""Разовый ввод со снимка: только для вошедшего пользователя и по флагу сервера."""
import asyncio
from collections import deque
from os import getenv
from threading import BoundedSemaphore, Lock
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Request

from .application.photo_label import read_pack
from .application.photo_products import MAX_BYTES, photo_products, pixels
from .gemini_adapter import create_client
from .generation_runner import GenerationBusy, GenerationTimedOut


def available() -> bool:
    return getenv("SMARTBITE_PHOTO_INPUT", "").casefold() == "true" and bool(getenv("GEMINI_API_KEY", "").strip())


class PhotoQuota:
    """Предел затрат прототипа на процесс: 3 попытки на аккаунт и 24 суммарно за 10 минут."""

    def __init__(self):
        self._recent = deque()
        self._lock = Lock()

    def take(self, owner) -> bool:
        with self._lock:
            now = monotonic()
            while self._recent and self._recent[0][0] <= now - 600:
                self._recent.popleft()
            if len(self._recent) >= 24 or sum(uid == owner for _, uid in self._recent) >= 3:
                return False
            self._recent.append((now, owner))
            return True


quota = PhotoQuota()


async def _read(request: Request) -> bytes:
    if request.headers.get("content-type") != "application/octet-stream" or request.headers.get("content-encoding"):
        raise HTTPException(415, "Выберите фотографию JPEG или PNG в форме подбора.")
    size = request.headers.get("content-length")
    if size is not None and (len(size) > 8 or not size.isascii() or not size.isdigit() or int(size) > MAX_BYTES):
        raise HTTPException(413, "Снимок слишком большой.")
    data = bytearray()
    async for part in request.stream():
        if len(data) + len(part) > MAX_BYTES:
            raise HTTPException(413, "Снимок слишком большой.")
        data.extend(part)
    try:
        pixels(data)
        if size is not None and len(data) != int(size):
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Не удалось прочитать снимок. Выберите другой.") from None
    return bytes(data)


def _recognize(body: bytes) -> list[str]:
    return photo_products(body, create_client())


def label_available() -> bool:
    return available() and getenv("SMARTBITE_PHOTO_LABEL", "").casefold() == "true"


def _label(body: bytes) -> dict[str, str] | None:
    return read_pack(body, create_client())


def create_router(current_user, runner):
    router = APIRouter()
    uploads = BoundedSemaphore(2)

    async def process(request, user, recognize):
        if not available():
            raise HTTPException(404, "Ввод по фото сейчас недоступен. Перечислите продукты вручную.")
        busy = "Сейчас распознают другие снимки. Подождите немного или введите продукты вручную."
        if not uploads.acquire(blocking=False):
            raise HTTPException(429, busy)
        try:
            try:
                body = await asyncio.wait_for(_read(request), timeout=10)
            except TimeoutError:
                raise HTTPException(408, "Не удалось загрузить фото вовремя.") from None
            if not quota.take(user.id):
                raise HTTPException(429, "Достигнут лимит фото. Подождите 10 минут или введите продукты вручную.")
            try:
                return await runner.run(recognize, body)
            except GenerationBusy:
                raise HTTPException(429, busy) from None
            except (GenerationTimedOut, TimeoutError):
                raise HTTPException(504, "Распознавание заняло слишком много времени.") from None
            except (RuntimeError, ValueError, RecursionError):
                raise HTTPException(503, "Не удалось разобрать фото. Попробуйте другой снимок или введите продукты вручную.") from None
        finally:
            uploads.release()

    @router.post(
        "/api/products/photo",
        openapi_extra={"requestBody": {"required": True, "content": {
            "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
        }, "description": "Ширина и высота uint16 BE (1–512), затем RGB8 по строкам."}},
    )
    async def recognize_products(request: Request, user=Depends(current_user)) -> dict[str, list[str]]:
        return {"products": await process(request, user, _recognize)}

    @router.post(
        "/api/nutrition/label-photo",
        openapi_extra={"requestBody": {"required": True, "content": {
            "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
        }, "description": "Ширина и высота uint16 BE (1–512), затем RGB8 по строкам."}},
    )
    async def recognize_label(request: Request, user=Depends(current_user)) -> dict[str, dict[str, str] | None]:
        if not label_available():
            raise HTTPException(404, "Чтение этикеток сейчас недоступно.")
        return {"facts": await process(request, user, _label)}

    return router
