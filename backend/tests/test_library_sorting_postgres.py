"""Порядок SQL на PostgreSQL без записи и с изоляцией владельца."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.database import engine
from app.models import Recipe, RecipeNutritionSettings, User
from app.recipe_library import library_order

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")


@pytest.mark.parametrize("sort,indices", [
    ("newest", [3, 2, 1, 0]), ("oldest", [0, 1, 2, 3]),
    ("time_asc", [3, 1, 0, 2]), ("difficulty_asc", [3, 1, 0, 2]),
    ("kcal_asc", [1, 3, 0, 2]), ("protein_desc", [3, 0, 1, 2]),
])
def test_postgres_order_in_readonly_transaction(sort, indices):
    with Session(engine, expire_on_commit=False) as db:
        users, ids = [], []
        try:
            users = [User(email=f"sort-{uuid4().hex}@example.test", password_salt="synthetic", password_hash="synthetic")
                     for _ in range(2)]
            db.add_all(users)
            db.flush()
            for index, (minutes, difficulty, kcal, protein) in enumerate([
                (20, 4, 100, 5), (10, 2, 0, 0), (None, None, None, None),
                (10, 1, 100, 5), (1, 1, 0, 30),
            ]):
                recipe = Recipe(user_id=users[index == 4].id, mode="from_products", title="Синтетический рис",
                    is_saved=True, created_at=datetime(2026, 12, 21, tzinfo=timezone.utc),
                    preparation_time_minutes=minutes, estimated_difficulty=difficulty,
                    ingredients=[{"name": "рис", "quantity": None}],
                    steps=[{"instruction": "Сварите рис", "duration_minutes": 20}])
                if kcal is not None:
                    recipe.nutrition_settings = RecipeNutritionSettings(servings=1, kcal_per_serving=kcal,
                        protein_per_serving=protein, fat_per_serving=0, carbs_per_serving=0)
                db.add(recipe)
                db.flush()
                ids.append(recipe.id)
            owner_ids = [user.id for user in users]
            db.commit()
            db.execute(text("SET TRANSACTION READ ONLY"))
            query = select(Recipe.id).where(Recipe.user_id == owner_ids[0]).order_by(*library_order(sort))
            expected = [ids[index] for index in indices]
            assert list(db.scalars(query)) == expected
            assert list(db.scalars(query.offset(1).limit(2))) == expected[1:3]
            assert db.scalar(select(func.count(Recipe.id)).where(Recipe.user_id == owner_ids[0])) == 4
            foreign = select(Recipe.id).where(Recipe.user_id == owner_ids[1]).order_by(*library_order(sort))
            assert list(db.scalars(foreign)) == [ids[4]]
        finally:
            db.rollback()
            if users:
                db.execute(delete(User).where(User.id.in_([user.id for user in users])))
                db.commit()
