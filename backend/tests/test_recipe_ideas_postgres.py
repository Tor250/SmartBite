"""Те же источники рекомендаций в изолированной настоящей PostgreSQL."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.database import engine
from app.main import _feedback_preferences
from app.models import Profile, Recipe, RecipeRating, User, utc_now

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")


@pytest.fixture
def idea_data():
    ids = []
    with Session(engine) as db:
        try:
            users = [User(email=f"idea-{uuid4().hex}@example.test", password_hash="synthetic", password_salt="synthetic")
                     for _ in range(2)]
            for user in users:
                user.profile = Profile(use_preferences=True, learn_from_feedback=True, save_history=True)
            db.add_all(users)
            db.flush()
            ids = [user.id for user in users]
            db.commit()
            yield db, users
        finally:
            db.rollback()
            for user_id in ids:
                user = db.get(User, user_id)
                if user:
                    db.delete(user)
            db.commit()


def store(db, user, title, *, liked=True, ingredients=("рис", "томат"), age=1, rating_age=0):
    recipe = Recipe(user_id=user.id, title=title, mode="from_products", is_saved=True,
                    created_at=utc_now() - timedelta(days=age),
                    ingredients=[dict(name=name, quantity="100 г") for name in ingredients], steps=["Приготовьте рис."])
    db.add(recipe)
    db.flush()
    db.add(RecipeRating(user_id=user.id, recipe_id=recipe.id, liked=liked,
                        created_at=utc_now() - timedelta(minutes=rating_age)))
    db.commit()
    return recipe


def test_postgres_context_is_owner_scoped_even_for_inconsistent_rating(idea_data):
    db, users = idea_data
    store(db, users[0], "Своё блюдо")
    foreign = store(db, users[1], "Чужое блюдо", ingredients=("сыр",))
    db.add(RecipeRating(user_id=users[0].id, recipe_id=foreign.id, liked=True))
    db.commit()
    value = _feedback_preferences(db, users[0].id, include_recent=True)
    assert "Своё блюдо" in str(value) and "рис, томат" in str(value)
    assert "Чужое блюдо" not in str(value) and "сыр" not in str(value)


def test_postgres_feedback_limit_and_history_time_window(idea_data):
    db, users = idea_data
    for i in range(11):
        store(db, users[0], f"Оценка {i}", age=8, rating_age=i,
              ingredients=("курица",) if i == 10 else ("рис", "томат"))
    now = utc_now()
    db.add_all([Recipe(user_id=users[0].id, title=title, mode="from_products", created_at=at)
                for title, at in [("Недавнее блюдо", now - timedelta(days=1)),
                                  ("Старое блюдо", now - timedelta(days=8)),
                                  ("Будущее блюдо", now + timedelta(days=1))]])
    db.commit()
    value = _feedback_preferences(db, users[0].id, include_recent=True)
    assert "Оценка 10" not in str(value)
    assert "курица" not in str(value)
    recent = next(item for item in value if item.startswith("Недавние подборы:"))
    assert "Недавнее блюдо" in recent and "Старое блюдо" not in recent and "Будущее блюдо" not in recent


@pytest.mark.parametrize("include_recent", [False, True])
def test_postgres_history_is_read_only_when_requested(idea_data, include_recent):
    db, users = idea_data
    store(db, users[0], "Оценённый источник")
    value = _feedback_preferences(db, users[0].id, include_recent=include_recent)
    assert any("положительно оценённых" in item for item in value)
    assert any(item.startswith("Недавние подборы:") for item in value) is include_recent


def test_postgres_deletion_and_updated_rating_take_effect_without_cache(idea_data):
    db, users = idea_data
    recipe = store(db, users[0], "Исчезающий источник")
    assert any("положительно оценённых" in item for item in _feedback_preferences(db, users[0].id))
    recipe.rating.liked = False
    db.commit()
    assert not any("положительно оценённых" in item for item in _feedback_preferences(db, users[0].id))
    db.delete(recipe)
    db.commit()
    assert _feedback_preferences(db, users[0].id, include_recent=True) == []
