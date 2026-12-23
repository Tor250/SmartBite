"""Настоящая PostgreSQL: собственный EXISTS до count/page, без размножения строк."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.database import engine
from app.models import Recipe, RecipeRating, User
from app.recipe_library import library_conditions

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")
NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)


def make_users(db):
    users = [User(email=f"taste-filter-pg-{uuid4().hex}@example.test",
                  password_salt="synthetic", password_hash="synthetic") for _ in range(2)]
    db.add_all(users)
    db.flush()
    return [user.id for user in users]


def make_recipe(db, user_id, score="absent"):
    row = Recipe(user_id=user_id, mode="from_products", title="Синтетический рис", created_at=NOW, is_saved=True)
    db.add(row)
    db.flush()
    if score != "absent":
        db.add(RecipeRating(user_id=user_id, recipe_id=row.id, taste_score=score))
    return row.id


def cleanup(db, user_ids):
    db.rollback()
    db.execute(delete(User).where(User.id.in_(user_ids)))
    db.commit()


@pytest.mark.parametrize("taste,indices", [
    ("any", range(7)), ("high", [3, 4]), ("medium", [2]), ("low", [0, 1]), ("unrated", [5, 6]),
])
def test_postgres_boundaries_and_count_before_page_in_read_only_transaction(taste, indices):
    with Session(engine, expire_on_commit=False) as db:
        user_ids = []
        try:
            user_ids = make_users(db)
            ids = [make_recipe(db, user_ids[0], score) for score in [1, 2, 3, 4, 5, None, "absent"]]
            make_recipe(db, user_ids[1], 5)
            db.commit()
            db.execute(text("SET TRANSACTION READ ONLY"))
            conditions = [Recipe.user_id == user_ids[0], Recipe.is_saved.is_(True),
                          *library_conditions(taste=taste, rating_user_id=user_ids[0], mode="from_products")]
            total = db.scalar(select(func.count(Recipe.id)).where(*conditions))
            statement = select(Recipe.id).where(*conditions).order_by(Recipe.created_at.desc(), Recipe.id.desc())
            expected = [ids[i] for i in reversed(list(indices))]
            assert total == len(expected)
            assert list(db.scalars(statement)) == expected
            assert list(db.scalars(statement.limit(1))) == expected[:1]
            assert list(db.scalars(statement.offset(1).limit(1))) == expected[1:2]
        finally:
            cleanup(db, user_ids)


def test_foreign_rating_cannot_match_owner_or_duplicate_count():
    with Session(engine, expire_on_commit=False) as db:
        user_ids = []
        try:
            user_ids = make_users(db)
            rated = make_recipe(db, user_ids[0], 5)
            unrated = make_recipe(db, user_ids[0])
            foreign = make_recipe(db, user_ids[1], 5)
            # Усиливаем SQL guard даже для искусственно неконсистентного хранилища.
            db.add_all([RecipeRating(user_id=user_ids[1], recipe_id=identity, taste_score=5)
                        for identity in [rated, unrated]])
            db.commit()
            for user_id, taste, expected in [(user_ids[0], "high", [rated]),
                                             (user_ids[0], "unrated", [unrated]),
                                             (user_ids[1], "high", [foreign])]:
                conditions = [Recipe.user_id == user_id, *library_conditions(taste=taste, rating_user_id=user_id)]
                assert db.scalar(select(func.count(Recipe.id)).where(*conditions)) == 1
                assert list(db.scalars(select(Recipe.id).where(*conditions))) == expected
        finally:
            cleanup(db, user_ids)
