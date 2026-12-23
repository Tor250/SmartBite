"""Настоящая PostgreSQL: владелец до cap, READ ONLY и свежие изменения источников."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app import saved_labels
from app.database import engine
from app.models import RecipeNutritionItem, User
from app.saved_labels import saved_label_list
from test_saved_labels import NOW, make_owner, make_recipe

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")


def cleanup(db, user_ids):
    db.rollback()
    db.execute(delete(User).where(User.id.in_(user_ids)))
    db.commit()


def test_query_runs_in_read_only_and_returns_only_manual_owner_data():
    with Session(engine, expire_on_commit=False) as db:
        users = []
        try:
            owner, other = make_owner(db, uuid4().hex), make_owner(db, uuid4().hex)
            users.extend((owner, other))
            record = make_recipe(db, owner, labels=[dict(kcal=0.0, protein=0.0, fat=0.0, carbs=0.0)])
            make_recipe(db, owner, labels=[dict(food_id="off:12345678", product_name="PRIVATE_OFF")])
            make_recipe(db, other, labels=[dict(product_name="PRIVATE_FOREIGN")])
            identity = record.id
            db.commit()
            db.execute(text("SET TRANSACTION READ ONLY"))
            db.execute(text("SET LOCAL statement_timeout = '5s'"))
            result = saved_label_list(db, user_id=owner)
            assert len(result.items) == 1 and result.items[0].key == f"{identity}:0"
            assert result.items[0].kcal == 0 and result.items[0].recipe_created_at.utcoffset() == timedelta(0)
            assert result.nutrient_basis == "100g" and not result.limited
            with pytest.raises(DBAPIError) as failure:
                db.execute(update(RecipeNutritionItem).where(RecipeNutritionItem.recipe_id == identity).values(kcal=1))
            assert failure.value.orig.sqlstate == "25006"
        finally:
            cleanup(db, users)


def test_owner_and_manual_filter_precede_cohort_cap_in_postgres(monkeypatch):
    with Session(engine, expire_on_commit=False) as db:
        users = []
        try:
            owner, other = make_owner(db, uuid4().hex), make_owner(db, uuid4().hex)
            users.extend((owner, other))
            records = [make_recipe(db, owner, labels=[dict(product_name=f"Своя {i}")]) for i in range(3)]
            for i in range(4):
                make_recipe(db, other, labels=[dict(product_name=f"Чужая {i}")], created_at=NOW + timedelta(days=1))
                make_recipe(db, owner, labels=[dict(food_id="ru:synthetic")], created_at=NOW + timedelta(days=1))
            expected = [f"{records[2].id}:0", f"{records[1].id}:0"]
            db.commit()
            monkeypatch.setattr(saved_labels, "MAX_RECIPES", 2)
            result = saved_label_list(db, user_id=owner)
            assert [row.key for row in result.items] == expected and result.limited is True
            monkeypatch.setattr(saved_labels, "MAX_ITEMS", 1)
            result = saved_label_list(db, user_id=owner)
            assert len(result.items) == 1 and result.items[0].key == expected[0] and result.limited is True
        finally:
            cleanup(db, users)


def test_edit_and_source_deletion_in_another_session_are_visible():
    with Session(engine, expire_on_commit=False) as setup:
        users = []
        try:
            owner = make_owner(setup, uuid4().hex)
            users.append(owner)
            record = make_recipe(setup, owner, labels=[{}])
            identity = record.id
            setup.commit()
            with Session(engine) as reader, Session(engine) as writer:
                assert saved_label_list(reader, user_id=owner).items[0].kcal == 60
                writer.execute(update(RecipeNutritionItem).where(RecipeNutritionItem.recipe_id == identity).values(kcal=77))
                writer.commit()
                assert saved_label_list(reader, user_id=owner).items[0].kcal == 77
                writer.execute(delete(RecipeNutritionItem).where(RecipeNutritionItem.recipe_id == identity))
                writer.commit()
                assert saved_label_list(reader, user_id=owner).items == ()
        finally:
            cleanup(setup, users)
