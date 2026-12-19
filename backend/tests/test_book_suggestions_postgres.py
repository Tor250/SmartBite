"""Настоящая PostgreSQL проверяет границы владельца и новую проверку книги."""
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.book_suggestions import select_from_book
from app.database import engine
from app.models import Profile, Recipe, RecipeRating, User, utc_now

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")


def test_book_selection_in_real_postgres_excludes_other_owner_unsaved_and_new_exclusion():
    ids = []
    with Session(engine) as db:
        try:
            users = [User(email=f"book-{uuid4().hex}@example.test",
                          password_hash="synthetic", password_salt="synthetic") for _ in range(2)]
            for user in users:
                user.profile = Profile(use_preferences=True, learn_from_feedback=True, save_history=False)
                user.profile.preferences = ["томат"]
            db.add_all(users)
            db.flush()
            ids = [u.id for u in users]
            records = []
            for user, saved, name in [(users[0], True, "томат"), (users[0], False, "рис"), (users[1], True, "томат")]:
                item = Recipe(user_id=user.id, title=name, mode="from_products", is_saved=saved,
                              created_at=utc_now() - timedelta(days=1),
                              ingredients=[{"name": name, "quantity": "100 г"}],
                              steps=[f"Подготовьте {name}"])
                db.add(item)
                db.flush()
                db.add(RecipeRating(user_id=user.id, recipe_id=item.id, liked=True))
                records.append(item.id)
            db.commit()
            own = db.get(User, ids[0])
            result = select_from_book(db, own)
            assert result.considered == 1
            assert [i.recipe_id for i in result.suggestions] == [records[0]]
            assert "liked" in result.suggestions[0].reasons
            own.profile.exclusions = ["томат"]
            db.commit()
            assert select_from_book(db, own).suggestions == []
        finally:
            db.rollback()
            for user_id in ids:
                user = db.get(User, user_id)
                if user:
                    db.delete(user)
            db.commit()
