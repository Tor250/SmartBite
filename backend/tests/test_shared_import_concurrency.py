"""Повторы исходных условий и цикл source-lock/удаление автора на синтетических данных."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session

from app import main, operation_metrics
from app.database import engine
from app.models import OperationMetric, ProductActivity, Profile, Recipe, RecipeImportOperation, User, utc_now
from test_api import auth, register
from test_operation_metrics import metric


@pytest.fixture
def immediate_import_validation(monkeypatch):
    class ImmediateRunner:
        async def run(self, function, *args):
            # Настоящий прикладной сценарий с локальным supplied-рецептом.
            return function(*args)

    class NoExternalModel:
        def generate(self, *_args, **_kwargs):
            raise AssertionError("Сохранение не должно вызывать внешнюю генерацию")

    monkeypatch.setattr(main, "generation_runner", ImmediateRunner())
    monkeypatch.setattr(main, "generator", NoExternalModel())
    monkeypatch.setattr(main, "reviewer", None)


@pytest.mark.parametrize("source_conditions", [
    {"equipment": ["кастрюля"]},
    {"request_context": "Простой рецепт из томата"},
    {"difficulty": 4},
    {"difficulty_min": 1, "difficulty_max": 3},
], ids=["equipment-only", "context-only", "legacy-difficulty-only", "difficulty-range-only"])
def test_repeat_preserves_the_only_original_preference_condition(
    api_client, db_session, immediate_import_validation, source_conditions,
):
    account = register(api_client, "replay-condition@example.test")
    headers = {**auth(account["access_token"]), "Idempotency-Key": str(uuid4())}
    payload = {
        "source": {"mode": "preferences", "description": None, "preferences": [],
                   "products": [], **source_conditions},
        "recipe": {
            "title": "Нарезанный томат",
            "ingredients": [{"name": "томат", "quantity": "100 г"}],
            "steps": [{"instruction": "Нарежьте томат.", "duration_minutes": 2}],
            "preparation_time_minutes": 2, "estimated_difficulty": 2,
        },
    }
    first = api_client.post("/api/recipes/import", headers=headers, json=payload)
    repeated = api_client.post("/api/recipes/import", headers=headers, json=payload)
    assert first.status_code == repeated.status_code == 201, (first.text, repeated.text)
    assert first.json()["id"] == repeated.json()["id"]
    for field in ("equipment", "request_context", "difficulty", "difficulty_min", "difficulty_max"):
        assert repeated.json()[field] == first.json()[field]
    owner_id = account["user_id"]
    assert db_session.scalar(select(func.count(Recipe.id)).where(Recipe.user_id == owner_id)) == 1
    assert db_session.scalar(select(func.count(RecipeImportOperation.user_id)).where(
        RecipeImportOperation.user_id == owner_id)) == 1
    assert db_session.scalar(select(func.count(ProductActivity.id)).where(
        ProductActivity.user_id == owner_id, ProductActivity.event_type == "saved")) == 1


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужны настоящие блокировки PostgreSQL")
def test_shared_source_lock_does_not_prune_metrics_held_by_deleting_author(
    monkeypatch, immediate_import_validation, caplog,
):
    """Импорт держит исходный Recipe, DELETE автора — его старую метрику."""
    marker = uuid4().hex
    source_locked = Event()
    delete_at_source = Event()
    deleting_connection = {}
    owner_ids = []
    listener_installed = False
    original_add_activity = main.add_activity

    def timed_session():
        db = Session(engine, expire_on_commit=False)
        db.execute(text("SET LOCAL lock_timeout = '5000ms'"))
        db.execute(text("SET LOCAL statement_timeout = '10000ms'"))
        return db

    def observe_delete(connection, _cursor, statement, _parameters, _context, _many):
        normalized = " ".join(statement.casefold().split())
        if connection is deleting_connection.get("value") and normalized.startswith("delete from recipes "):
            # forget_metrics уже завершился и держит удаляемую старую метрику.
            delete_at_source.set()

    try:
        with Session(engine, expire_on_commit=False) as seed:
            author = User(email=f"lock-author-{marker}@example.test",
                          password_salt="synthetic", password_hash="synthetic",
                          email_verified_at=utc_now(), profile=Profile())
            recipient = User(email=f"lock-recipient-{marker}@example.test",
                             password_salt="synthetic", password_hash="synthetic",
                             email_verified_at=utc_now(), profile=Profile())
            seed.add_all([author, recipient])
            seed.flush()
            owner_ids = [author.id, recipient.id]
            source = Recipe(user_id=author.id, mode="from_products", is_saved=True,
                title="Рис", input_products=["рис"],
                ingredients=[{"name": "рис", "quantity": "100 г"}],
                steps=[{"instruction": "Сварите рис за 10 минут.", "duration_minutes": 10}],
                preparation_time_minutes=10, share_token=uuid4().hex)
            seed.add(source)
            seed.add(metric(user_id=author.id,
                occurred_at=utc_now() - timedelta(days=operation_metrics.RETENTION_DAYS + 1)))
            seed.commit()
            source_id, share_token = source.id, source.share_token
        key = str(uuid4())

        def pause_before_activity(db, user, record, event_type, *args, **kwargs):
            assert user.id == owner_ids[1] and event_type == "saved"
            assert kwargs.get("cleanup") is False
            # main вызывает этот участок только после FOR SHARE исходного рецепта.
            source_locked.set()
            assert delete_at_source.wait(timeout=5), "Удаление автора не дошло до исходного Recipe"
            return original_add_activity(db, user, record, event_type, *args, **kwargs)

        monkeypatch.setattr(main, "add_activity", pause_before_activity)
        event.listen(engine, "before_cursor_execute", observe_delete)
        listener_installed = True

        def import_copy():
            with timed_session() as db:
                user = db.get(User, owner_ids[1])
                return asyncio.run(main.import_shared_recipe(
                    share_token, main.SharedImportRequest(), user, db, key)).id

        def delete_author():
            with timed_session() as db:
                deleting_connection["value"] = db.connection()
                user = db.get(User, owner_ids[0])
                asyncio.run(main.delete_account(user, db))

        with ThreadPoolExecutor(max_workers=2) as pool:
            importing = pool.submit(import_copy)
            try:
                assert source_locked.wait(timeout=5), "Импорт не дошёл до удержания исходного Recipe"
                deleting = pool.submit(delete_author)
                copy_id = importing.result(timeout=15)
                deleting.result(timeout=15)
            finally:
                # При дефекте освобождаем конечное ожидание своего импортера.
                delete_at_source.set()

        with Session(engine) as verify:
            assert verify.get(User, owner_ids[0]) is None
            assert verify.get(Recipe, source_id) is None
            copy = verify.get(Recipe, copy_id)
            assert copy is not None and copy.user_id == owner_ids[1] and copy.is_saved is True
            assert verify.scalar(select(func.count(Recipe.id)).where(
                Recipe.user_id == owner_ids[1])) == 1
            assert verify.scalar(select(func.count(RecipeImportOperation.user_id)).where(
                RecipeImportOperation.user_id == owner_ids[1])) == 1
            assert verify.scalar(select(func.count(ProductActivity.id)).where(
                ProductActivity.user_id == owner_ids[1], ProductActivity.event_type == "saved")) == 1
            assert verify.scalar(select(func.count(OperationMetric.id)).where(
                OperationMetric.user_id == owner_ids[0])) == 0
        assert "product_activity_write_failed" not in caplog.text
    finally:
        delete_at_source.set()
        if listener_installed:
            event.remove(engine, "before_cursor_execute", observe_delete)
        with timed_session() as cleanup:
            for owner_id in reversed(owner_ids):
                user = cleanup.get(User, owner_id)
                if user is not None:
                    cleanup.delete(user)
            cleanup.commit()
