"""Повторная проверка библиотеки на настоящей изолированной PostgreSQL."""
from uuid import uuid4

import pytest
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app import main
from app.database import engine, get_db
from app.models import User
from test_api import auth, register
from test_library_availability import make_recipe, assert_redacted

pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")


@pytest.fixture
def pg_library(api_client):
    previous = main.app.dependency_overrides[get_db]
    with Session(engine, expire_on_commit=False) as db:
        async def override():
            yield db
        main.app.dependency_overrides[get_db] = override
        owner_ids = []
        try:
            account = register(api_client, f"availability-{uuid4().hex}@example.test")
            owner_ids.append(account["user_id"])
            headers = auth(account["access_token"])
            assert api_client.put("/api/profile", headers=headers, json={"allergies": ["молоко"]}).status_code == 200
            blocked = make_recipe(db, account["user_id"])
            ready = make_recipe(db, account["user_id"], product="рис", title="Синтетический рис")
            yield api_client, db, headers, blocked, ready
        finally:
            db.rollback()
            if owner_ids:
                db.execute(delete(User).where(User.id.in_(owner_ids)))
                db.commit()
            main.app.dependency_overrides[get_db] = previous


def test_postgres_library_projection_is_readonly_and_keeps_page_counts(pg_library):
    client, db, headers, blocked, ready = pg_library
    db.rollback()
    db.execute(text("SET TRANSACTION READ ONLY"))
    data = client.get("/api/recipes/page", headers=headers, params={"page_size": 1, "sort": "oldest"})
    assert data.status_code == 200
    assert data.json()["total"] == data.json()["pages"] == 2
    assert_redacted(data.json()["items"][0], blocked.id)
    history = client.get("/api/recipes/history", headers=headers).json()
    assert {item["id"] for item in history} == {blocked.id, ready.id}
    db.rollback()
    assert blocked.ingredients == [{"name": "молоко", "quantity": "100 г"}]


def test_postgres_profile_change_restores_recipe_and_delete_needs_no_content_access(pg_library):
    client, db, headers, blocked, _ = pg_library
    assert client.get(f"/api/recipes/{blocked.id}", headers=headers).status_code == 422
    assert client.put("/api/profile", headers=headers, json={"allergies": []}).status_code == 200
    data = client.get("/api/recipes/page", headers=headers).json()
    record = next(item for item in data["items"] if item["id"] == blocked.id)
    assert record["availability"] == "available" and record["ingredients"] == blocked.ingredients
    assert client.put("/api/profile", headers=headers, json={"allergies": ["молоко"]}).status_code == 200
    assert client.delete(f"/api/recipes/{blocked.id}", headers=headers).status_code == 204
    assert client.get(f"/api/recipes/{blocked.id}", headers=headers).status_code == 404
