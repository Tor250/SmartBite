"""БЖУ в настоящей PostgreSQL: SQL, READ ONLY и изоляция владельца."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.database import engine
from app.models import Recipe, User
from app.nutrition_api import EstimateRequest
from app.nutrition_store import save_settings
from app.recipe_library import library_conditions

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")


@pytest.mark.parametrize("bounds,indices", [
    ({"protein_min": 10.1, "protein_max": 10.1}, [1, 0]),
    ({"fat_max": 0}, [3, 1, 0]),
    ({"carbs_min": 15, "fat_min": 5}, [2]),
    ({"protein_max": 0, "carbs_max": 0}, [3]),
])
def test_postgres_macro_conditions_apply_before_count_page_without_writes(bounds, indices):
    with Session(engine, expire_on_commit=False) as db:
        user_ids = []
        try:
            users = [User(email=f"macro-pg-{uuid4().hex}@example.test", password_salt="synthetic", password_hash="synthetic")
                     for _ in range(2)]
            db.add_all(users)
            db.flush()
            user_ids = [user.id for user in users]
            ids = []
            for index in range(6):
                row = Recipe(user_id=user_ids[index == 5], mode="from_products", is_saved=True,
                    title="Синтетический рис", created_at=datetime(2026, 12, 21, tzinfo=timezone.utc),
                    ingredients=[{"name": "рис", "quantity": None}],
                    steps=[{"instruction": "Сварите рис", "duration_minutes": 20}])
                db.add(row)
                db.flush()
                ids.append(row.id)
                facts = dict(kcal=200.0, protein=20.2, fat=0.0, carbs=10.4)
                if index == 2:
                    facts.update(protein=12.4, fat=10.2, carbs=30.0)
                if index == 3:
                    facts = dict.fromkeys(facts, 0.0)
                request = EstimateRequest(items=[dict(name="рис", quantity=None,
                    grams=None if index == 4 else 100.0, label=dict(name="Своя этикетка", **facts))], servings=2)
                save_settings(db, row, request)
            db.rollback()
            db.execute(text("SET TRANSACTION READ ONLY"))
            conditions = [Recipe.user_id == user_ids[0], Recipe.is_saved.is_(True),
                          *library_conditions(**bounds)]
            total = db.scalar(select(func.count(Recipe.id)).where(*conditions))
            query = select(Recipe.id).where(*conditions).order_by(Recipe.created_at.desc(), Recipe.id.desc())
            expected = [ids[index] for index in indices]
            assert total == len(expected)
            assert list(db.scalars(query)) == expected
            assert list(db.scalars(query.limit(1))) == expected[:1]
            assert list(db.scalars(query.offset(1).limit(1))) == expected[1:2]
        finally:
            db.rollback()
            if user_ids:
                db.execute(delete(User).where(User.id.in_(user_ids)))
                db.commit()
