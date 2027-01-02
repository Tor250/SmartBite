"""Повторная локальная проверка после входа без генерации и сохранения."""

from copy import deepcopy
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app import main
from app.auth_service import create_user, new_session, token_digest
from app.database import engine, get_db
from app.models import LoginSession, ProductActivity, Recipe, RecipeImportOperation, User, utc_now
from test_api import auth, register
from test_shared_import import transient_payload

PATH = "/api/recipes/recheck"


@pytest.fixture
def owner(api_client, monkeypatch):
    account = register(api_client, "recovery@example.test")
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Повторная проверка не обращается к поставщику")
    monkeypatch.setattr(main, "_runtime", forbidden)
    monkeypatch.setattr(main, "generator", object())
    monkeypatch.setattr(main, "reviewer", object())
    return account


def counts(db):
    return tuple(db.scalar(select(func.count()).select_from(model))
        for model in [Recipe, RecipeImportOperation, ProductActivity, LoginSession])


def test_recheck_does_not_generate_store_import_or_emit_activity(api_client, db_session, owner):
    headers = auth(owner["access_token"])
    assert api_client.put("/api/profile", headers=headers, json={"ai_review_enabled": True}).status_code == 200
    body = transient_payload()
    body["source"]["ai_review_enabled"] = True
    before = counts(db_session)
    for _ in range(2):
        response = api_client.post(PATH, headers=headers, json=body)
        assert response.status_code == 200 and response.json() == {"valid": True}
        assert response.headers["Cache-Control"] == "no-store"
        assert "authorization" in response.headers["Vary"].lower()
    assert counts(db_session) == before
    assert not any(word in response.text for word in [owner["email"], owner["access_token"], "recipe", "presentation_receipt"])


def test_current_profile_and_explicit_exclusions_are_rechecked(api_client, db_session, owner):
    headers = auth(owner["access_token"])
    body = transient_payload()
    assert api_client.post(PATH, headers=headers, json=body).status_code == 200
    explicit = deepcopy(body)
    explicit["source"]["exclusions"] = ["рис"]
    assert api_client.post(PATH, headers=headers, json=explicit).status_code == 422
    assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["рис"]}).status_code == 200
    before = counts(db_session)
    assert api_client.post(PATH, headers=headers, json=body).status_code == 422
    assert counts(db_session) == before


def test_owner_scope_uses_authenticated_profile_without_exposing_other_owner(api_client, owner):
    second = register(api_client, "recovery-second@example.test")
    assert api_client.put("/api/profile", headers=auth(owner["access_token"]), json={"exclusions": ["рис"]}).status_code == 200
    body = transient_payload()
    assert api_client.post(PATH, headers=auth(owner["access_token"]), json=body).status_code == 422
    assert api_client.post(PATH, headers=auth(second["access_token"]), json=body).json() == {"valid": True}


def test_expired_unknown_and_unverified_sessions_do_not_write(api_client, db_session, owner):
    body = transient_payload()
    assert api_client.post(PATH, json=body).status_code == 401
    assert api_client.post(PATH, headers=auth("synthetic-invalid-token"), json=body).status_code == 401
    row = db_session.scalar(select(LoginSession).where(LoginSession.token_hash == token_digest(owner["access_token"])))
    row.expires_at = utc_now() - timedelta(seconds=1)
    db_session.commit()
    before = counts(db_session)
    response = api_client.post(PATH, headers=auth(owner["access_token"]), json=body)
    assert response.status_code == 401 and response.headers["Cache-Control"] == "no-store"
    assert counts(db_session) == before
    row.expires_at = utc_now() + timedelta(days=1)
    db_session.get(User, owner["user_id"]).email_verified_at = None
    db_session.commit()
    response = api_client.post(PATH, headers=auth(owner["access_token"]), json=body)
    assert response.status_code == 403 and response.json()["detail"]["code"] == "EMAIL_NOT_VERIFIED"


@pytest.mark.parametrize("change", [
    lambda body: body.update(owner=42),
    lambda body: body["recipe"].update(title=""),
    lambda body: body["recipe"].update(ingredients=[]),
    lambda body: body["recipe"].update(steps=[]),
    lambda body: body["recipe"].update(estimated_difficulty=0),
    lambda body: body["recipe"].update(steps=[{"instruction": "Сварите рис.", "duration_minutes": 0}]),
    lambda body: body["source"].update(exclusions=["PRIVATE_UNSUPPORTED_INPUT"]),
])
def test_bad_structure_or_unknown_rules_are_closed(api_client, db_session, owner, change):
    body = transient_payload()
    change(body)
    before = counts(db_session)
    response = api_client.post(PATH, headers=auth(owner["access_token"]), json=body)
    assert response.status_code == 422 and response.headers["Cache-Control"] == "no-store"
    assert counts(db_session) == before


def test_recheck_does_not_create_new_import_key_or_mutate_a_pending_operation(api_client, db_session, owner, monkeypatch):
    # Импорт проверяет тот же исходный JSON; повторная проверка не становится новой попыткой записи.
    monkeypatch.setattr(main, "_runtime", lambda _provider: (None, None))
    headers = {**auth(owner["access_token"]), "Idempotency-Key": "12345678-1234-4234-8234-123456789abc"}
    body = transient_payload()
    saved = api_client.post("/api/recipes/import", headers=headers, json=body)
    assert saved.status_code == 201
    before = counts(db_session)
    assert api_client.post(PATH, headers=headers, json=body).json() == {"valid": True}
    assert counts(db_session) == before
    repeat = api_client.post("/api/recipes/import", headers=headers, json=body)
    assert repeat.status_code == 201 and repeat.json()["id"] == saved.json()["id"]


def test_swagger_describes_authenticated_read_only_recheck(api_client, owner):
    operation = api_client.get("/openapi.json").json()["paths"][PATH]["post"]
    assert operation["security"]
    assert {"200", "401", "403", "422", "503"}.issubset(operation["responses"])


@pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Нужна изолированная PostgreSQL")
def test_postgres_recheck_works_inside_read_only_transaction(api_client, owner):
    previous = main.app.dependency_overrides[get_db]
    # Основная fixture использует внешнюю транзакцию. Для другого соединения
    # создаём отдельного синтетического владельца и действительно фиксируем его.
    with Session(engine, expire_on_commit=False) as writer:
        account = create_user(writer, f"recheck-readonly-{uuid4().hex}@example.test", "synthetic-readonly-password-123")
        account.email_verified_at = utc_now()
        token = new_session(writer, account)
        writer.commit()
        try:
            with Session(engine) as reader:
                reader.execute(text("SET TRANSACTION READ ONLY"))
                def dependency():
                    yield reader
                main.app.dependency_overrides[get_db] = dependency
                response = api_client.post(PATH, headers=auth(token), json=transient_payload())
                assert response.status_code == 200 and response.json() == {"valid": True}
        finally:
            main.app.dependency_overrides[get_db] = previous
            writer.execute(delete(User).where(User.id == account.id))
            writer.commit()
