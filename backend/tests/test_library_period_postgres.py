"""Период библиотеки проверяется SQL-запросом в настоящей изолированной PostgreSQL."""
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import engine
from app.models import Recipe, User
from app.recipe_library import library_conditions


pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")


@pytest.mark.parametrize("zone, day, first, after", [
    ("Europe/Moscow", date(2026, 12, 19), datetime(2026, 12, 18, 21, tzinfo=timezone.utc),
     datetime(2026, 12, 19, 21, tzinfo=timezone.utc)),
    ("America/New_York", date(2026, 3, 8), datetime(2026, 3, 8, 5, tzinfo=timezone.utc),
     datetime(2026, 3, 9, 4, tzinfo=timezone.utc)),
    ("America/New_York", date(2026, 11, 1), datetime(2026, 11, 1, 4, tzinfo=timezone.utc),
     datetime(2026, 11, 2, 5, tzinfo=timezone.utc)),
])
def test_local_period_mode_and_owner_precede_postgres_count_and_page(zone, day, first, after):
    user_ids = []
    with Session(engine) as session:
        try:
            users = [User(email=f"period-{uuid4().hex}@example.test",
                          password_salt="synthetic", password_hash="synthetic") for _ in range(2)]
            session.add_all(users)
            session.flush()
            user_ids = [user.id for user in users]
            moments = [first - timedelta(microseconds=1), first, after - timedelta(microseconds=1), after]
            recipes = [Recipe(user_id=users[0].id, mode="from_products", title="Рис",
                              created_at=moment, ingredients=[{"name": "рис", "quantity": "100 г"}],
                              steps=[{"instruction": "Сварите рис", "duration_minutes": 20}])
                       for moment in moments]
            session.add_all(recipes)
            session.add(Recipe(user_id=users[0].id, mode="preferences", title="По пожеланиям", created_at=first))
            session.add(Recipe(user_id=users[1].id, mode="from_products", title="Чужой рецепт", created_at=first))
            session.commit()
            expected_ids = [recipes[2].id, recipes[1].id]
            session.expire_all()
            filters = [Recipe.user_id == user_ids[0], *library_conditions(
                mode="from_products", created_from=day, created_to=day, timezone_name=zone)]
            total = session.scalar(select(func.count(Recipe.id)).where(*filters))
            query = select(Recipe.id).where(*filters).order_by(Recipe.created_at.desc(), Recipe.id.desc())
            assert total == 2
            assert list(session.scalars(query)) == expected_ids
            assert list(session.scalars(query.limit(1))) == expected_ids[:1]
            assert list(session.scalars(query.offset(1).limit(1))) == expected_ids[1:]
        finally:
            session.rollback()
            for user_id in user_ids:
                user = session.get(User, user_id)
                if user is not None:
                    session.delete(user)
            session.commit()
