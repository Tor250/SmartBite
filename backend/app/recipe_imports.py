"""Повторяемое явное сохранение: только хеши операции и независимая копия."""
import hashlib
import json
from uuid import UUID

from sqlalchemy import select
from .models import Recipe, RecipeImportOperation


class ImportOperationError(ValueError):
    """Конфликт ключа или уже удалённый результат операции."""
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def import_identity(key, payload, *, required=False):
    """UUIDv4 ограничивает размер ключа; его открытое значение не сохраняется."""
    if key is None:
        if required:
            raise ValueError("Для сохранения нужен ключ операции UUIDv4.")
        return None
    try:
        value = UUID(key)
    except (ValueError, AttributeError, TypeError):
        raise ValueError("Ключ операции должен быть UUIDv4.") from None
    if value.version != 4 or len(key) != 36 or str(value) != key.lower():
        raise ValueError("Ключ операции должен быть UUIDv4.")
    digest = hashlib.sha256(str(value).encode()).hexdigest()
    request_hash = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    return digest, request_hash


def imported_recipe(db, user_id, identity):
    """Возвращает прежний результат, сохраняя tombstone после его удаления."""
    if identity is None:
        return None
    operation = db.get(RecipeImportOperation, (user_id, identity[0]), populate_existing=True)
    if operation is None:
        return None
    if operation.request_hash != identity[1]:
        raise ImportOperationError("IMPORT_KEY_CONFLICT", "Этим ключом уже сохранён другой рецепт. Начните новое сохранение.")
    record = db.scalar(select(Recipe).where(Recipe.id == operation.recipe_id, Recipe.user_id == user_id))
    if record is None:
        raise ImportOperationError("IMPORT_DELETED", "Сохранённая копия удалена. Начните новое сохранение.")
    return record


def remember_import(db, user_id, identity, record):
    """Результат и ключ фиксируются одной транзакцией с рецептом."""
    if identity is not None:
        db.flush()
        db.add(RecipeImportOperation(user_id=user_id, key_hash=identity[0],
            request_hash=identity[1], recipe_id=record.id))
        db.flush()
