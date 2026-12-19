"""Сохранение общей ссылки: действия разных владельцев, повторы и удаление."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import main
from app.database import engine
from app.models import ProductActivity, Profile, Recipe, RecipeImportOperation, User, utc_now
from app.recipe_imports import import_identity
from test_api import auth, register


def setup_shared(client, db, ingredient="рис"):
    author = register(client, "author@example.test")
    recipient = register(client, "recipient@example.test")
    source = Recipe(user_id=author["user_id"], mode="from_products", is_saved=True,
        title="Рецепт", ingredients=[{"name": ingredient, "quantity": "100 г"}],
        steps=[{"instruction": "Подготовьте ингредиенты.", "duration_minutes": 2}],
        preparation_time_minutes=10, estimated_difficulty=2, personal_difficulty=5,
        input_products=[ingredient], description="Приватные пожелания автора",
        request_context="Приватный контекст", request_preferences=["приватный вкус"],
        request_exclusions=["молоко"], equipment=["кастрюля"])
    db.add(source)
    db.commit()
    shared = client.post(f"/api/recipes/{source.id}/share", headers=auth(author["access_token"]))
    assert shared.status_code == 200
    token = shared.json()["share_url"].rsplit("/", 1)[1]
    return author, recipient, source, token


def post_shared(client, recipient, token, key=None, **kwargs):
    headers = auth(recipient["access_token"])
    headers["Idempotency-Key"] = key or str(uuid4())
    return client.post(f"/api/shared/recipes/{token}/import", headers=headers, json={}, **kwargs)


def saved_events(db, user_id):
    return db.scalar(select(func.count(ProductActivity.id)).where(
        ProductActivity.user_id == user_id, ProductActivity.event_type == "saved"))


def transient_payload():
    return {"source": {"mode": "from_products", "products": ["рис"]},
            "recipe": {"title": "Рис", "ingredients": [{"name": "рис", "quantity": "100 г"}],
                       "steps": [{"instruction": "Промойте рис."}], "preparation_time_minutes": 5}}


def test_shared_copy_is_private_independent_and_can_be_rated(api_client, db_session):
    author, recipient, source, token = setup_shared(api_client, db_session)
    original_rating = api_client.put(f"/api/recipes/{source.id}/rating", headers=auth(author["access_token"]),
        json={"liked": False, "taste_score": 1, "review": "Личный отзыв автора"})
    assert original_rating.status_code == 200
    response = post_shared(api_client, recipient, token)
    assert response.status_code == 201
    copy = response.json()
    assert copy["id"] != source.id and copy["is_saved"] is True and copy["mode"] == "preferences"
    assert copy["input_products"] == [] and copy["missing_products"] == ["рис"]
    assert copy["request_context"] is copy["parent_recipe_id"] is None
    assert copy["request_preferences"] == copy["request_exclusions"] == copy["equipment"] == []
    assert copy["personal_difficulty"] is copy["taste_score"] is copy["review"] is copy["liked"] is None
    assert copy["estimated_difficulty"] == 2 and copy["kcal_per_serving"] is None
    assert "Приватн" not in response.text and "Личный отзыв" not in response.text
    rated = api_client.put(f'/api/recipes/{copy["id"]}/rating', headers=auth(recipient["access_token"]),
        json={"taste_score": 5, "clarity_score": 4, "liked": True, "review": "Удобно приготовить"})
    assert rated.status_code == 200 and rated.json()["taste_score"] == 5
    assert api_client.get(f"/api/recipes/{source.id}", headers=auth(author["access_token"])).json()["taste_score"] == 1
    assert api_client.get(f'/api/recipes/{copy["id"]}', headers=auth(author["access_token"])).status_code == 404
    assert saved_events(db_session, recipient["user_id"]) == 1


def test_lost_response_and_repeat_key_create_one_copy_and_one_event(api_client, db_session):
    _, recipient, _, token = setup_shared(api_client, db_session)
    key = str(uuid4())
    first = post_shared(api_client, recipient, token, key)
    second = post_shared(api_client, recipient, token, key)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert saved_events(db_session, recipient["user_id"]) == 1
    operations = db_session.scalars(select(RecipeImportOperation)).all()
    assert len(operations) == 1 and key != operations[0].key_hash and len(operations[0].key_hash) == 64
    assert token not in operations[0].request_hash
    new = post_shared(api_client, recipient, token)
    assert new.status_code == 201 and new.json()["id"] != first.json()["id"]


def test_same_key_is_scoped_to_account(api_client, db_session):
    _, recipient, _, token = setup_shared(api_client, db_session)
    third = register(api_client, "third@example.test")
    key = str(uuid4())
    first = post_shared(api_client, recipient, token, key)
    second = post_shared(api_client, third, token, key)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]
    assert saved_events(db_session, recipient["user_id"]) == saved_events(db_session, third["user_id"]) == 1


def test_key_conflicts_across_links_and_import_kinds(api_client, db_session):
    _, recipient, source, token = setup_shared(api_client, db_session)
    key = str(uuid4())
    assert post_shared(api_client, recipient, token, key).status_code == 201
    changed = post_shared(api_client, recipient, token + "other", key)
    assert changed.status_code == 409 and changed.json()["detail"]["code"] == "IMPORT_KEY_CONFLICT"
    response = api_client.post("/api/recipes/import", headers={**auth(recipient["access_token"]), "Idempotency-Key": key},
        json=transient_payload())
    assert response.status_code == 409 and response.json()["detail"]["code"] == "IMPORT_KEY_CONFLICT"
    assert db_session.get(Recipe, source.id) is not None


def test_deleted_copy_is_tombstone_until_explicit_new_operation(api_client, db_session):
    _, recipient, _, token = setup_shared(api_client, db_session)
    key = str(uuid4())
    first = post_shared(api_client, recipient, token, key)
    assert api_client.delete(f'/api/recipes/{first.json()["id"]}', headers=auth(recipient["access_token"])).status_code == 204
    replay = post_shared(api_client, recipient, token, key)
    assert replay.status_code == 409 and replay.json()["detail"]["code"] == "IMPORT_DELETED"
    operation = db_session.scalars(select(RecipeImportOperation)).one()
    assert operation.recipe_id is None
    assert post_shared(api_client, recipient, token).status_code == 201


def test_unfavorite_replay_does_not_save_again(api_client, db_session):
    _, recipient, _, token = setup_shared(api_client, db_session)
    key = str(uuid4())
    response = post_shared(api_client, recipient, token, key)
    recipe_id = response.json()["id"]
    assert api_client.delete(f"/api/recipes/{recipe_id}/save", headers=auth(recipient["access_token"])).status_code == 200
    replay = post_shared(api_client, recipient, token, key)
    assert replay.status_code == 201 and replay.json()["is_saved"] is False
    assert saved_events(db_session, recipient["user_id"]) == 1


@pytest.mark.parametrize("action", ["revoke", "delete_recipe", "delete_author"])
def test_source_lifecycle_does_not_delete_saved_copy(api_client, db_session, action):
    author, recipient, source, token = setup_shared(api_client, db_session)
    key = str(uuid4())
    first = post_shared(api_client, recipient, token, key)
    if action == "revoke":
        response = api_client.delete(f"/api/recipes/{source.id}/share", headers=auth(author["access_token"]))
    elif action == "delete_recipe":
        response = api_client.delete(f"/api/recipes/{source.id}", headers=auth(author["access_token"]))
    else:
        response = api_client.delete("/api/account", headers=auth(author["access_token"]))
    assert response.status_code == 204
    assert post_shared(api_client, recipient, token).status_code == 404
    replay = post_shared(api_client, recipient, token, key)
    assert replay.status_code == 201 and replay.json()["id"] == first.json()["id"]
    assert api_client.get(f'/api/recipes/{first.json()["id"]}', headers=auth(recipient["access_token"])).status_code == 200


def test_current_recipient_allergy_and_unknown_ingredient_fail_closed(api_client, db_session):
    _, recipient, source, token = setup_shared(api_client, db_session)
    headers = auth(recipient["access_token"])
    assert api_client.put("/api/profile", headers=headers, json={"allergies": ["рис"]}).status_code == 200
    assert post_shared(api_client, recipient, token).status_code == 422
    assert saved_events(db_session, recipient["user_id"]) == 0
    assert api_client.put("/api/profile", headers=headers, json={"allergies": ["арахис"]}).status_code == 200
    source.ingredients = [{"name": "камут", "quantity": "100 г"}]
    source.request_exclusions = []
    db_session.commit()
    assert post_shared(api_client, recipient, token).status_code == 422
    assert db_session.scalar(select(func.count(RecipeImportOperation.user_id))) == 0


def test_profile_change_during_review_is_rechecked_before_insert(api_client, db_session, monkeypatch):
    _, recipient, _, token = setup_shared(api_client, db_session)
    original = main._validate_import
    async def change_after_review(request, profile):
        candidate = await original(request, profile)
        profile.allergies = ["рис"]
        db_session.commit()
        return candidate
    monkeypatch.setattr(main, "_validate_import", change_after_review)
    assert post_shared(api_client, recipient, token).status_code == 422
    assert saved_events(db_session, recipient["user_id"]) == 0


def test_revocation_during_review_prevents_new_copy(api_client, db_session, monkeypatch):
    _, recipient, source, token = setup_shared(api_client, db_session)
    original = main._validate_import
    async def revoke_after_review(request, profile):
        candidate = await original(request, profile)
        source.share_token = None
        db_session.commit()
        return candidate
    monkeypatch.setattr(main, "_validate_import", revoke_after_review)
    assert post_shared(api_client, recipient, token).status_code == 404
    assert saved_events(db_session, recipient["user_id"]) == 0


@pytest.mark.parametrize("key", ["", "invalid", "0" * 1000, "00000000-0000-0000-0000-000000000000"])
def test_invalid_key_rejected_without_new_copy(api_client, db_session, key):
    _, recipient, _, token = setup_shared(api_client, db_session)
    response = api_client.post(f"/api/shared/recipes/{token}/import",
        headers={**auth(recipient["access_token"]), "Idempotency-Key": key}, json={})
    assert response.status_code == 422
    assert saved_events(db_session, recipient["user_id"]) == 0


def test_shared_requires_auth_key_and_empty_body(api_client, db_session):
    _, recipient, _, token = setup_shared(api_client, db_session)
    path = f"/api/shared/recipes/{token}/import"
    assert api_client.post(path, json={}).status_code == 401
    assert api_client.post(path, headers=auth(recipient["access_token"]), json={}).status_code == 422
    assert api_client.post(path, headers={**auth(recipient["access_token"]), "Idempotency-Key": str(uuid4())},
        json={"author_id": 1}).status_code == 422


def test_transient_legacy_calls_remain_valid_and_optional_key_is_idempotent(api_client, db_session):
    account = register(api_client)
    headers = auth(account["access_token"])
    body = transient_payload()
    assert api_client.post("/api/recipes/import", headers=headers, json=body).status_code == 201
    key_headers = {**headers, "Idempotency-Key": str(uuid4())}
    first = api_client.post("/api/recipes/import", headers=key_headers, json=body)
    repeated = api_client.post("/api/recipes/import", headers=key_headers, json=deepcopy(body))
    assert first.status_code == repeated.status_code == 201
    assert first.json()["id"] == repeated.json()["id"]
    changed = deepcopy(body)
    changed["recipe"]["title"] = "Другой рис"
    conflict = api_client.post("/api/recipes/import", headers=key_headers, json=changed)
    assert conflict.status_code == 409
    assert saved_events(db_session, account["user_id"]) == 2


def test_account_delete_cascades_operation_records(api_client, db_session):
    _, recipient, _, token = setup_shared(api_client, db_session)
    assert post_shared(api_client, recipient, token).status_code == 201
    assert api_client.delete("/api/account", headers=auth(recipient["access_token"])).status_code == 204
    assert db_session.scalar(select(func.count(RecipeImportOperation.user_id))) == 0


def test_uuid_is_normalized_and_payload_order_does_not_change_fingerprint():
    key = str(uuid4())
    assert import_identity(key, {"b": 1, "a": 2}) == import_identity(key.upper(), {"a": 2, "b": 1})
    assert import_identity(None, {}) is None
    with pytest.raises(ValueError):
        import_identity(None, {}, required=True)


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Требуется отдельная PostgreSQL")
def test_postgres_concurrent_shared_imports_and_real_tombstone(monkeypatch):
    """Два независимых соединения одновременно сохраняют одну операцию."""
    marker = uuid4().hex
    ids = []
    with Session(engine) as db:
        author = User(email=f"share-author-{marker}@example.test", password_salt="s", password_hash="h",
            email_verified_at=utc_now(), profile=Profile())
        recipient = User(email=f"share-recipient-{marker}@example.test", password_salt="s", password_hash="h",
            email_verified_at=utc_now(), profile=Profile())
        db.add_all([author, recipient])
        db.flush()
        ids = [author.id, recipient.id]
        source = Recipe(user_id=author.id, mode="from_products", input_products=["рис"],
            title="Рис", ingredients=[{"name": "рис", "quantity": "100 г"}],
            steps=[{"instruction": "Промойте рис."}], share_token=uuid4().hex)
        db.add(source)
        db.commit()
        token, key = source.share_token, str(uuid4())
    from threading import Barrier
    barrier = Barrier(2, timeout=10)
    original = main._validate_import
    async def synchronize_review(request, profile):
        value = await original(request, profile)
        barrier.wait()
        return value
    monkeypatch.setattr(main, "_validate_import", synchronize_review)
    def save():
        with Session(engine, expire_on_commit=False) as db:
            db.execute(text("SET LOCAL statement_timeout = '10s'"))
            db.execute(text("SET LOCAL lock_timeout = '5s'"))
            user = db.get(User, ids[1])
            return asyncio.run(main.import_shared_recipe(token, main.SharedImportRequest(), user, db, key)).id
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(lambda _: save(), range(2)))
        assert first == second
        with Session(engine) as db:
            assert saved_events(db, ids[1]) == 1
            copy = db.get(Recipe, first)
            db.delete(copy)
            db.commit()
        monkeypatch.setattr(main, "_validate_import", original)
        with Session(engine) as db:
            user = db.get(User, ids[1])
            from fastapi import HTTPException
            with pytest.raises(HTTPException) as error:
                asyncio.run(main.import_shared_recipe(token, main.SharedImportRequest(), user, db, key))
            assert error.value.status_code == 409 and error.value.detail["code"] == "IMPORT_DELETED"
            assert db.scalars(select(RecipeImportOperation).where(RecipeImportOperation.user_id == ids[1])).one().recipe_id is None
    finally:
        with Session(engine) as db:
            for owner_id in reversed(ids):
                user = db.get(User, owner_id)
                if user is not None:
                    db.delete(user)
            db.commit()


def test_import_migration_roundtrip_preserves_existing_recipes(tmp_path, monkeypatch):
    from alembic import command
    from test_migrations import _alembic_config
    from sqlalchemy import create_engine, inspect
    url = f"sqlite:///{tmp_path / 'import-migration.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = _alembic_config(url)
    command.upgrade(config, "b72e913a6d05")
    db_engine = create_engine(url)
    with db_engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,email,password_salt,password_hash,created_at) VALUES (1,'migration@example.test','s','h','2026-12-03')"))
        connection.execute(text("INSERT INTO recipes (id,user_id,mode,is_saved,title,created_at) VALUES (1,1,'from_products',1,'Рис','2026-12-03')"))
    command.upgrade(config, "head")
    with db_engine.begin() as connection:
        assert "recipe_import_operations" in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT title FROM recipes")).scalar() == "Рис"
        connection.execute(text("INSERT INTO recipe_import_operations (user_id,key_hash,request_hash,recipe_id,created_at) VALUES (1,:key,:request,1,'2026-12-03')"),
            {"key": "a" * 64, "request": "b" * 64})
    command.downgrade(config, "b72e913a6d05")
    with db_engine.connect() as connection:
        assert "recipe_import_operations" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT title FROM recipes")).scalar() == "Рис"
    command.upgrade(config, "head")
    db_engine.dispose()
