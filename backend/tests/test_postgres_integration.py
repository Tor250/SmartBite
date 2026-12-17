from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app import main
from app.account_api import get_code_sender
from app.database import engine
from app.database import get_db
from app.generator import DemoRecipeGenerator
from app.email_codes import CodeCheck, CodePurpose, CodeRateLimited, DeliveryStatus, EmailCodeService
from app.email_code_store import SQLCodeStore
from app.models import Profile, ProfileSetting, Recipe, RecipeIngredientRow, RecipeStepRow, User, utc_now


pytestmark = pytest.mark.skipif(engine.dialect.name != "postgresql", reason="Требуется отдельная PostgreSQL для интеграционных тестов")


def test_postgres_round_trips_normalized_recipe_and_profile_rows():
    inspector = inspect(engine)
    assert {"profile_settings", "recipe_input_products", "recipe_ingredients", "recipe_steps", "recipe_missing_products", "recipe_equipment"}.issubset(
        set(inspector.get_table_names())
    )
    assert "preferences" not in {column["name"] for column in inspector.get_columns("profiles")}
    assert "ingredients" not in {column["name"] for column in inspector.get_columns("recipes")}

    user_id = None
    with Session(engine) as session:
        try:
            user = User(
                email=f"postgres-{uuid4().hex}@example.test",
                password_salt="test-salt",
                password_hash="test-hash",
                profile=Profile(
                    settings=[
                        ProfileSetting(kind="preference", position=0, value="острое"),
                        ProfileSetting(kind="preference", position=1, value="без мяса"),
                        ProfileSetting(kind="exclusion", position=0, value="арахис"),
                    ]
                ),
            )
            session.add(user)
            session.flush()
            user_id = user.id

            recipe = Recipe(
                user_id=user.id,
                mode="from_products",
                is_saved=False,
                input_products=["рис", "томат"],
                description=None,
                title="Рис с томатами",
                ingredients=[
                    {"name": "рис", "quantity": "100 г"},
                    {"name": "томат", "quantity": "1 шт."},
                ],
                preparation_time_minutes=None,
                steps=[
                    {"instruction": "Промойте рис.", "duration_minutes": 2},
                    {"instruction": "Приготовьте с томатами.", "duration_minutes": 18},
                ],
                missing_products=[],
                requested_difficulty=4,
                request_context="Готовлю без духовки.",
                equipment=["Микроволновка"],
                request_preferences=["на двоих"],
                request_exclusions=["молоко"],
            )
            session.add(recipe)
            session.commit()
            recipe_id = recipe.id

            session.expire_all()
            stored = session.get(Recipe, recipe_id)
            assert stored is not None
            assert stored.preparation_time_minutes is None
            assert stored.input_products == ["рис", "томат"]
            assert stored.ingredients[0] == {"name": "рис", "quantity": "100 г"}
            assert stored.steps[1] == {"instruction": "Приготовьте с томатами.", "duration_minutes": 18}
            assert stored.missing_products == []
            assert stored.requested_difficulty == 4
            assert stored.request_context == "Готовлю без духовки."
            assert stored.equipment == ["Микроволновка"]
            assert stored.request_preferences == ["на двоих"]
            assert stored.request_exclusions == ["молоко"]
            assert session.query(RecipeIngredientRow).filter_by(recipe_id=recipe_id).count() == 2
            assert session.query(RecipeStepRow).filter_by(recipe_id=recipe_id).count() == 2
            persisted_user = session.get(User, user_id)
            assert persisted_user is not None
            assert persisted_user.profile.preferences == ["острое", "без мяса"]
            assert persisted_user.profile.exclusions == ["арахис"]
            assert session.query(ProfileSetting).filter_by(profile_id=persisted_user.profile.id).count() == 3
        finally:
            session.rollback()
            if user_id is not None:
                persisted_user = session.get(User, user_id)
                if persisted_user is not None:
                    session.delete(persisted_user)
                    session.commit()


def test_postgres_email_codes_are_atomic_across_sessions():
    class Mailbox:
        messages = []

        def send_code(self, email, purpose, code):
            self.messages.append((email, purpose, code))
            return DeliveryStatus.ACCEPTED

    email = f"codes-{uuid4().hex}@example.test"
    sender = Mailbox()
    secret = b"synthetic-postgres-code-secret-32-bytes"
    now = utc_now()
    with Session(engine) as first, Session(engine) as second:
        user = User(email=email, password_salt="test-salt", password_hash="test-hash")
        first.add(user)
        first.commit()
        try:
            store = SQLCodeStore(first)
            service = EmailCodeService(store, sender, secret, clock=lambda: now)
            assert service.issue(email, CodePurpose.EMAIL_VERIFICATION).delivery_status is DeliveryStatus.ACCEPTED
            first.commit()
            code = sender.messages[-1][2]
            stale = SQLCodeStore(second).get(email, CodePurpose.EMAIL_VERIFICATION)
            assert stale is not None
            assert stale.created_at.tzinfo is not None
            assert stale.digest != code

            assert service.verify(email, CodePurpose.EMAIL_VERIFICATION, code) is CodeCheck.VERIFIED
            first.commit()
            assert not SQLCodeStore(second).replace(stale, replace(stale, revision=stale.revision + 1))
            second.rollback()
            assert service.verify(email, CodePurpose.EMAIL_VERIFICATION, code) is CodeCheck.ALREADY_USED

            with pytest.raises(CodeRateLimited):
                service.issue(email, CodePurpose.EMAIL_VERIFICATION)
            first.rollback()
            assert len(sender.messages) == 1

            later = now + timedelta(seconds=61)
            replacement = EmailCodeService(store, sender, secret, clock=lambda: later)
            replacement.issue(email, CodePurpose.EMAIL_VERIFICATION)
            first.commit()
            current = SQLCodeStore(second).get(email, CodePurpose.EMAIL_VERIFICATION)
            assert current.issue_id != stale.issue_id
            assert current.consumed_at is None
            assert replacement.verify(email, CodePurpose.EMAIL_VERIFICATION, sender.messages[-1][2]) is CodeCheck.VERIFIED
            first.commit()
        finally:
            second.rollback()
            first.rollback()
            first.delete(user)
            first.commit()
            assert SQLCodeStore(second).get(email, CodePurpose.EMAIL_VERIFICATION) is None


def test_postgres_account_recipe_book_feedback_and_password_reset(monkeypatch):
    email = f"workflow-{uuid4().hex}@example.test"
    password = "synthetic-password-123"
    messages = []

    class Mailbox:
        def send_code(self, address, purpose, code):
            messages.append((address, purpose, code))
            return DeliveryStatus.ACCEPTED

    async def postgres_db():
        with Session(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setitem(main.app.dependency_overrides, get_db, postgres_db)
    monkeypatch.setitem(main.app.dependency_overrides, get_code_sender, lambda: Mailbox())
    monkeypatch.setattr(main, "generator", DemoRecipeGenerator())
    monkeypatch.setenv("SMARTBITE_EMAIL_CODE_SECRET", "synthetic-postgres-api-secret-32-bytes")
    try:
        with TestClient(main.app) as client:
            registered = client.post("/api/auth/register", json={"email": email, "password": password})
            assert registered.status_code == 201
            assert "access_token" not in registered.json()
            confirmed = client.post("/api/auth/email/verify", json={
                "email": email, "password": password, "code": messages[-1][2],
            })
            assert confirmed.status_code == 200
            headers = {"Authorization": f"Bearer {confirmed.json()['access_token']}"}
            assert client.put("/api/profile", headers=headers, json={
                "preferences": ["без жарки"], "exclusions": ["молоко"],
            }).status_code == 200
            generated = client.post("/api/recipes/generate", headers=headers, json={
                "mode": "from_products", "products": ["рис", "томат"],
            })
            assert generated.status_code == 200
            recipe_id = generated.json()["id"]
            path = f"/api/recipes/{recipe_id}"
            assert client.put(f"{path}/save", headers=headers).status_code == 200
            assert [item["id"] for item in client.get("/api/recipes", headers=headers).json()] == [recipe_id]
            assert client.put(f"{path}/rating", headers=headers, json={
                "liked": True, "suitable": True, "review": "Понятные шаги.",
            }).status_code == 200
            shared = client.post(f"{path}/share", headers=headers)
            assert shared.status_code == 200
            share_url = shared.json()["share_url"]
            public = client.get(share_url)
            assert public.status_code == 200
            assert email not in public.text

            assert client.post("/api/auth/password/request", json={"email": email}).status_code == 202
            assert client.post("/api/auth/password/reset", json={
                "email": email, "code": messages[-1][2], "password": "new-synthetic-password-456",
            }).status_code == 200
            assert client.get("/api/profile", headers=headers).status_code == 401
            login = client.post("/api/auth/login", json={"email": email, "password": "new-synthetic-password-456"})
            assert login.status_code == 200
            new_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            restored = client.get(path, headers=new_headers).json()
            assert restored["is_saved"] is True
            assert restored["review"] == "Понятные шаги."
            assert client.delete("/api/account", headers=new_headers).status_code == 204
            assert client.get(share_url).status_code == 404
            with Session(engine) as session:
                assert SQLCodeStore(session).get(email, CodePurpose.EMAIL_VERIFICATION) is None
                assert SQLCodeStore(session).get(email, CodePurpose.PASSWORD_RESET) is None
    finally:
        with Session(engine) as session:
            user = session.scalar(select(User).where(User.email == email))
            if user is not None:
                session.delete(user)
                session.commit()
