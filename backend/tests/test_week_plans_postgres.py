"""Конкурирующие клиенты и внешние ключи в изолированной PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.database import engine
from app.models import Recipe, User, WeekPlan, WeekPlanEntry
from app.week_plans import Entry, InvalidPlan, PlanConflict, plan_page, read_plan, replace_plan

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")
WEEK = date(2027, 1, 4)


def setup(db):
    owner = User(email=f"week-{uuid4().hex}@example.test", password_salt="synthetic", password_hash="synthetic")
    db.add(owner)
    db.flush()
    recipe = Recipe(user_id=owner.id, mode="from_products", title="Синтетическое блюдо", is_saved=True)
    db.add(recipe)
    db.commit()
    return owner.id, recipe.id


@pytest.mark.parametrize("existing", [False, True])
def test_two_clients_create_or_replace_only_one_version(existing):
    with Session(engine, expire_on_commit=False) as admin:
        owner, identity = setup(admin)
        try:
            expected = 0
            if existing:
                replace_plan(admin, owner, WEEK, 0, (Entry(0, identity, 1, False),))
                admin.commit()
                expected = 1
            barrier = Barrier(2)
            def write(batches):
                with Session(engine) as client:
                    client.execute(text("SET LOCAL lock_timeout = '4s'"))
                    client.execute(text("SET LOCAL statement_timeout = '5s'"))
                    barrier.wait(timeout=3)
                    try:
                        replace_plan(client, owner, WEEK, expected, (Entry(0, identity, batches, False),))
                        client.commit()
                        return "saved", batches
                    except PlanConflict:
                        client.rollback()
                        return "conflict", batches
            with ThreadPoolExecutor(max_workers=2) as workers:
                futures = [workers.submit(write, value) for value in (2, 3)]
                results = [future.result(timeout=10) for future in futures]
            assert sorted(value[0] for value in results) == ["conflict", "saved"]
            winner = next(value[1] for value in results if value[0] == "saved")
            plan = read_plan(admin, owner, WEEK)
            assert plan.version == expected + 1 and plan.entries == (Entry(0, identity, winner, False),)
        finally:
            admin.rollback()
            admin.execute(delete(User).where(User.id == owner))
            admin.commit()


def test_read_only_storage_and_sql_cascades_do_not_keep_deleted_content():
    with Session(engine, expire_on_commit=False) as admin:
        owner, identity = setup(admin)
        try:
            replace_plan(admin, owner, WEEK, 0, (Entry(0, identity, 1, True),))
            admin.commit()
            with Session(engine) as reader:
                reader.execute(text("SET TRANSACTION READ ONLY"))
                assert read_plan(reader, owner, WEEK).entries[0].id == identity
                assert plan_page(reader, owner, None, 20)["items"][0]["dishes"] == 1
            admin.execute(delete(Recipe).where(Recipe.id == identity))
            admin.commit()
            assert read_plan(admin, owner, WEEK).entries == (Entry(0, None, 1, True),)
            admin.execute(delete(User).where(User.id == owner))
            admin.commit()
            assert admin.scalar(select(WeekPlan.id).where(WeekPlan.user_id == owner)) is None
            assert admin.scalar(select(WeekPlanEntry.plan_id).join(WeekPlan).where(WeekPlan.user_id == owner)) is None
        finally:
            admin.rollback()
            admin.execute(delete(User).where(User.id == owner))
            admin.commit()


def test_retaining_unsaved_rows_preserves_ownership_and_rolls_back_rejected_changes():
    with Session(engine, expire_on_commit=False) as admin:
        owner, first = setup(admin)
        other, foreign = setup(admin)
        try:
            second = Recipe(user_id=owner, mode="from_products", title="Вторая синтетическая запись", is_saved=True)
            admin.add(second)
            admin.flush()
            initial = (Entry(0, first, 1, False), Entry(1, second.id, 1, False))
            replace_plan(admin, owner, WEEK, 0, initial)
            admin.commit()
            admin.get(Recipe, first).is_saved = False
            second.is_saved = False
            admin.commit()
            with Session(engine) as client:
                result = replace_plan(client, owner, WEEK, 1, (initial[1],))
                client.commit()
                assert result.entries == (initial[1],) and result.version == 2
            for bad in [Entry(1, second.id, 2, False), Entry(4, second.id, 1, False), Entry(1, foreign, 1, False)]:
                with Session(engine) as client:
                    with pytest.raises(InvalidPlan):
                        replace_plan(client, owner, WEEK, 2, (bad,))
                    client.rollback()
            with Session(engine) as reader:
                result = read_plan(reader, owner, WEEK)
                assert result.version == 2 and result.entries == (initial[1],)
        finally:
            admin.rollback()
            admin.execute(delete(User).where(User.id.in_([owner, other])))
            admin.commit()
