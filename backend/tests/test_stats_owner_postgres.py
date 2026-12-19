"""Конкуренция импорта, счётчиков и удаления на отдельной синтетической PostgreSQL."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import main, operation_metrics, product_activity
from app.database import engine
from app.models import OperationMetric, ProductActivity, Profile, Recipe, User
from test_operation_metrics import metric


pytestmark = pytest.mark.skipif(
    engine.dialect.name != "postgresql",
    reason="Блокировки строк проверяются на отдельной PostgreSQL.",
)


@pytest.fixture
def owner_id():
    with Session(engine) as db:
        user = User(email=f"owner-lock-{uuid4().hex}@example.test",
                    password_salt="synthetic", password_hash="synthetic",
                    profile=Profile(collect_statistics=False))
        db.add(user)
        db.commit()
        value = user.id
    try:
        yield value
    finally:
        with Session(engine) as db:
            user = db.get(User, value)
            if user is not None:
                db.delete(user)
                db.commit()


def limited_session():
    db = Session(engine, expire_on_commit=False)
    db.execute(text("SET LOCAL lock_timeout = '1500ms'"))
    db.execute(text("SET LOCAL statement_timeout = '5000ms'"))
    return db


def import_request():
    return main.SaveTransientRequest.model_validate({
        "source": {"mode": "from_products", "products": ["рис", "томат"]},
        "recipe": {
            "title": "Рис с томатом",
            "ingredients": [{"name": "рис", "quantity": "100 г"},
                            {"name": "томат", "quantity": "100 г"}],
            "preparation_time_minutes": 20,
            "steps": [{"instruction": "Сварите рис за 20 минут, нарежьте томат и смешайте.",
                       "duration_minutes": 20}],
            "missing_products": [],
        },
    })


@pytest.fixture
def local_runner(monkeypatch):
    class Runner:
        async def run(self, function, *args):
            # Сценарий и проверки настоящие; внешняя модель для импорта не нужна.
            return function(*args)
    monkeypatch.setattr(main, "generation_runner", Runner())
    monkeypatch.setattr(main, "reviewer", None)


@pytest.mark.parametrize("operation", ["metric", "activity", "presentation"])
def test_fk_key_share_does_not_drop_owner_statistics(owner_id, operation, caplog):
    receipt = "synthetic-presentation-" + uuid4().hex
    import hashlib
    with Session(engine) as seed:
        recipe = Recipe(user_id=owner_id, mode="from_products", title="Синтетический рис")
        seed.add(recipe)
        seed.add(metric(user_id=owner_id, presentation_hash=hashlib.sha256(receipt.encode()).hexdigest()))
        seed.commit()
        recipe_id = recipe.id
    with limited_session() as foreign_key_holder:
        # INSERT держит настоящий FK KEY SHARE до завершения другой транзакции.
        foreign_key_holder.add(Recipe(user_id=owner_id, mode="from_products", title="Другая запись"))
        foreign_key_holder.flush()
        with limited_session() as db:
            user = db.get(User, owner_id)
            if operation == "metric":
                trace = operation_metrics.Trace("generate", "from_products", "demo")
                trace.finish("success")
                command = main.GenerateRecipeCommand("from_products", ["рис"], None, [], [])
                assert operation_metrics._persist(db, user, trace, command)
                assert db.scalar(select(func.count(OperationMetric.id)).where(
                    OperationMetric.user_id == owner_id)) == 2
            elif operation == "activity":
                product_activity.add_activity(db, user, db.get(Recipe, recipe_id), "saved")
                db.commit()
                assert db.scalar(select(func.count(ProductActivity.id)).where(
                    ProductActivity.user_id == owner_id)) == 1
            else:
                product_activity.acknowledge_presentation(db, user, receipt)
                assert db.scalar(select(OperationMetric.presented_at).where(
                    OperationMetric.user_id == owner_id)) is not None
        foreign_key_holder.rollback()
    assert "write_failed" not in caplog.text


def test_parallel_imports_keep_both_recipes_and_both_events(owner_id, local_runner, caplog):
    barrier = Barrier(2)
    def save():
        with limited_session() as db:
            user = db.get(User, owner_id)
            _ = user.profile
            barrier.wait(timeout=5)
            return asyncio.run(main.save_transient_recipe(import_request(), user, db)).id
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(save) for _ in range(2)]
        recipe_ids = [future.result(timeout=12) for future in futures]
    assert len(set(recipe_ids)) == 2
    with Session(engine) as db:
        assert db.scalar(select(func.count(Recipe.id)).where(Recipe.user_id == owner_id)) == 2
        assert db.scalar(select(func.count(ProductActivity.id)).where(
            ProductActivity.user_id == owner_id, ProductActivity.event_type == "saved")) == 2
    assert "write_failed" not in caplog.text


def test_account_delete_wins_before_import_insert_without_deadlock(
    owner_id, local_runner, monkeypatch,
):
    waiting = Event()
    original_lock = product_activity.lock_activity_owner
    def observed_lock(db, user):
        waiting.set()
        return original_lock(db, user)
    monkeypatch.setattr(main, "lock_activity_owner", observed_lock)
    monkeypatch.setattr(product_activity, "lock_activity_owner", observed_lock)

    def save():
        with limited_session() as db:
            user = db.get(User, owner_id)
            _ = user.profile
            try:
                asyncio.run(main.save_transient_recipe(import_request(), user, db))
            except HTTPException as error:
                return error.status_code
            return 201

    with limited_session() as deleting:
        user = deleting.get(User, owner_id)
        original_lock(deleting, user)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(save)
            try:
                assert waiting.wait(timeout=5)
                # DELETE уже держит Profile; импорт ещё не держит FK User.
                asyncio.run(main.delete_account(user, deleting))
            finally:
                # При регрессии снимаем собственную блокировку до ожидания потока.
                deleting.rollback()
            assert future.result(timeout=12) == 401
    with Session(engine) as db:
        assert db.get(User, owner_id) is None
        for model in (Recipe, OperationMetric, ProductActivity):
            assert db.scalar(select(func.count(model.id)).where(model.user_id == owner_id)) == 0

def test_writer_finishes_before_waiting_delete_and_all_owned_rows_disappear(
    owner_id, local_runner, monkeypatch,
):
    waiting = Event()
    original_lock = product_activity.lock_activity_owner
    with Session(engine) as seed:
        seed.add(metric(user_id=owner_id))
        seed.commit()
    with limited_session() as writing:
        user = writing.get(User, owner_id)
        original_lock(writing, user)
        def observed_lock(db, current):
            if db is not writing:
                waiting.set()
            return original_lock(db, current)
        monkeypatch.setattr(main, "lock_activity_owner", observed_lock)
        def delete():
            with limited_session() as db:
                current = db.get(User, owner_id)
                asyncio.run(main.delete_account(current, db))
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(delete)
            try:
                assert waiting.wait(timeout=5)
                saved = asyncio.run(main.save_transient_recipe(import_request(), user, writing))
                assert saved.id is not None
            finally:
                writing.rollback()
            future.result(timeout=12)
    with Session(engine) as db:
        assert db.get(User, owner_id) is None
        for model in (Recipe, OperationMetric, ProductActivity):
            assert db.scalar(select(func.count(model.id)).where(model.user_id == owner_id)) == 0

def test_import_and_metric_persist_both_finish_without_lost_events(owner_id, local_runner, caplog):
    barrier = Barrier(2)
    def write(kind):
        with limited_session() as db:
            user = db.get(User, owner_id)
            _ = user.profile
            barrier.wait(timeout=5)
            if kind == "import":
                return asyncio.run(main.save_transient_recipe(import_request(), user, db)).id
            trace = operation_metrics.Trace("generate", "from_products", "demo")
            trace.finish("success")
            command = main.GenerateRecipeCommand("from_products", ["рис"], None, [], [])
            return operation_metrics._persist(db, user, trace, command)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(write, kind) for kind in ("import", "metric")]
        assert all(future.result(timeout=12) for future in futures)
    with Session(engine) as db:
        for model in (Recipe, OperationMetric, ProductActivity):
            assert db.scalar(select(func.count(model.id)).where(model.user_id == owner_id)) == 1
    assert "write_failed" not in caplog.text
