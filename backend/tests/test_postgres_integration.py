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


@pytest.mark.filterwarnings("error:DELETE statement.*:sqlalchemy.exc.SAWarning")
def test_postgres_nutrition_settings_survive_a_new_session_and_delete_with_recipe():
    from app.nutrition_api import EstimateRequest, NutritionItem
    from app.nutrition_store import read_settings, save_settings
    from app.models import RecipeNutritionItem, RecipeNutritionSettings

    user_id = recipe_id = None
    try:
        with Session(engine) as session:
            user = User(email=f"nutrition-{uuid4().hex}@example.test", password_salt="test-salt", password_hash="test-hash")
            session.add(user)
            session.flush()
            user_id = user.id
            recipe = Recipe(user_id=user.id, mode="from_products", title="Рис", ingredients=[{"name": "рис", "quantity": "100 г"}],
                            input_products=["рис"], steps=[{"instruction": "Сварить рис.", "duration_minutes": 20}], missing_products=[])
            session.add(recipe)
            session.commit()
            recipe_id = recipe.id
            saved = save_settings(session, recipe, EstimateRequest(items=[NutritionItem(name="рис", quantity="100 г", grams=250.0)], servings=3))
            assert saved.result.complete is True
        with Session(engine) as session:
            recipe = session.get(Recipe, recipe_id)
            reopened = read_settings(recipe)
            assert reopened.servings == 3 and reopened.items[0].grams == 250
            assert reopened.result.total.kcal == saved.result.total.kcal
            session.delete(recipe)
            session.commit()
            assert session.get(RecipeNutritionSettings, recipe_id) is None
            assert session.scalars(select(RecipeNutritionItem).where(RecipeNutritionItem.recipe_id == recipe_id)).all() == []
    finally:
        if user_id is not None:
            with Session(engine) as session:
                user = session.get(User, user_id)
                if user: session.delete(user); session.commit()


def test_postgres_library_filters_and_personal_score_survive_new_session():
    from app.models import RecipeNutritionSettings
    from app.nutrition_api import EstimateRequest, NutritionItem
    from app.nutrition_store import save_settings
    from app.recipe_library import library_conditions
    user_id = None
    try:
        with Session(engine) as session:
            user = User(email=f"library-{uuid4().hex}@example.test", password_salt="s", password_hash="h")
            session.add(user)
            session.flush()
            user_id = user.id
            recipe = Recipe(user_id=user.id, mode="from_products", title="Рис",
                requested_difficulty=5, estimated_difficulty=4, personal_difficulty=2,
                ingredients=[{"name": "рис", "quantity": "100 г"}],
                steps=[{"instruction": "Промойте рис.", "duration_minutes": 2}], preparation_time_minutes=20)
            session.add(recipe)
            session.flush()
            result = save_settings(session, recipe, EstimateRequest(items=[NutritionItem(name="рис", quantity="100 г")], servings=2))
            recipe_id = recipe.id
            kcal = result.result.per_serving.kcal
        with Session(engine) as session:
            stored = session.get(Recipe, recipe_id)
            assert stored.estimated_difficulty == 4 and stored.personal_difficulty == 2 and stored.requested_difficulty == 5
            assert stored.nutrition_settings.kcal_per_serving == kcal
            found = session.scalars(select(Recipe).where(Recipe.user_id == user_id, *library_conditions(
                difficulty_min=2, difficulty_max=2, kcal_min=kcal, kcal_max=kcal, time_max=20))).all()
            assert [record.id for record in found] == [recipe_id]
            assert session.scalar(select(Recipe.id).where(Recipe.user_id == user_id, *library_conditions(kcal_state="unknown"))) is None
            stored.personal_difficulty = None
            session.commit()
        with Session(engine) as session:
            assert session.get(Recipe, recipe_id).estimated_difficulty == 4
            assert session.scalar(select(Recipe.id).where(Recipe.user_id == user_id, *library_conditions(difficulty_max=2))) is None
    finally:
        if user_id is not None:
            with Session(engine) as session:
                user = session.get(User, user_id)
                if user:
                    session.delete(user)
                    session.commit()


def test_postgres_operation_metrics_include_legacy_false_and_keep_account_cascade():
    from app.models import OperationMetric
    from app.operation_report import operation_report
    from test_operation_metrics import metric
    user_id = None
    with Session(engine) as session:
        baseline = operation_report(session, "today", "UTC").totals.requests
    try:
        with Session(engine) as session:
            user = User(email=f"metrics-{uuid4().hex}@example.test", password_salt="s", password_hash="h",
                        profile=Profile(collect_statistics=True))
            session.add(user)
            session.flush()
            user_id = user.id
            session.add(metric(user_id=user_id))
            session.commit()
        with Session(engine) as session:
            report = operation_report(session, "today", "UTC")
            assert report.totals.requests == baseline + 1
            assert session.scalar(select(OperationMetric.id).where(OperationMetric.user_id == user_id)) is not None
            user = session.get(User,user_id)
            user.profile.collect_statistics = False
            session.commit()
            report = operation_report(session, "today", "UTC")
            assert report.totals.requests == baseline + 1
            session.delete(user)
            session.commit()
        with Session(engine) as session:
            assert session.scalar(select(OperationMetric.id).where(OperationMetric.user_id == user_id)) is None
    finally:
        if user_id is not None:
            with Session(engine) as session:
                user = session.get(User,user_id)
                if user:
                    session.delete(user)
                    session.commit()


def test_postgres_presentation_is_atomic_and_activity_ignores_legacy_flag():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import hashlib, secrets
    from app.models import OperationMetric, ProductActivity
    from app.product_activity import acknowledge_presentation, add_activity
    from app.operation_metrics import forget_metrics
    from test_operation_metrics import metric
    receipt = secrets.token_urlsafe(32)
    user_id = None
    try:
        with Session(engine) as session:
            user=User(email=f"activity-{uuid4().hex}@example.test",password_salt="s",password_hash="h",profile=Profile(collect_statistics=True))
            session.add(user)
            session.flush()
            user_id=user.id
            recipe=Recipe(user_id=user_id,mode="from_products",title="Рис",
                ingredients=[{"name":"рис","quantity":"100 г"}],steps=[{"instruction":"Сварите рис.","duration_minutes":20}])
            session.add(recipe)
            session.flush()
            recipe_id=recipe.id
            session.add(metric(user_id=user_id,presentation_hash=hashlib.sha256(receipt.encode()).hexdigest()))
            add_activity(session,user,recipe,"saved")
            session.commit()
        barrier=Barrier(2)
        def acknowledge():
            with Session(engine) as session:
                user=session.get(User,user_id)
                barrier.wait(timeout=5)
                acknowledge_presentation(session,user,receipt)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs=[pool.submit(acknowledge) for _ in range(2)]
            for job in jobs:
                job.result(timeout=15)
        with Session(engine) as session:
            row=session.scalar(select(OperationMetric).where(OperationMetric.user_id==user_id))
            assert row.presented_at is not None
            first=row.presented_at
            user=session.get(User,user_id)
            acknowledge_presentation(session,user,receipt)
            assert session.scalar(select(OperationMetric.presented_at).where(OperationMetric.user_id==user_id))==first
            assert session.scalar(select(ProductActivity.id).where(ProductActivity.user_id==user_id)) is not None
            session.commit()
        # Идентичные конкурентные PUT/POST должны изменить состояние и счётчик один раз.
        from app import main
        import asyncio
        from starlette.requests import Request
        def simultaneous(action):
            barrier=Barrier(2)
            def run():
                with Session(engine) as session:
                    user=session.get(User,user_id)
                    barrier.wait(timeout=5)
                    return action(session,user)
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs=[pool.submit(run) for _ in range(2)]
                return [job.result(timeout=15) for job in jobs]
        simultaneous(lambda session,user: asyncio.run(main.save_recipe(recipe_id,user,session)))
        def share(session,user):
            request=Request({"type":"http","scheme":"http","server":("test",80),"headers":[],"path":"/","root_path":"","query_string":b""})
            return asyncio.run(main.share_recipe(recipe_id,request,user,session)).share_url
        links=simultaneous(share)
        assert links[0]==links[1]
        simultaneous(lambda session,user: asyncio.run(main.rate_recipe(recipe_id,main.RatingRequest(taste_score=4),user,session)))
        with Session(engine) as session:
            from sqlalchemy import func
            assert session.scalar(select(func.count(ProductActivity.id)).where(ProductActivity.user_id==user_id,ProductActivity.event_type=="saved"))==2
            assert session.scalar(select(func.count(ProductActivity.id)).where(ProductActivity.user_id==user_id,ProductActivity.event_type=="share_created"))==1
            assert session.scalar(select(func.count(ProductActivity.id)).where(ProductActivity.user_id==user_id,ProductActivity.event_type=="rated"))==1
            user=session.get(User,user_id)
            user.profile.collect_statistics=False
            forget_metrics(session,user_id)
            session.commit()
            add_activity(session,user,session.get(Recipe,recipe_id),"rated",{"taste_score":5})
            session.commit()
            assert session.scalar(select(ProductActivity.id).where(ProductActivity.user_id==user_id)) is not None
            user.profile.collect_statistics=True
            session.commit()
            add_activity(session,user,session.get(Recipe,recipe_id),"saved")
            session.commit()
            assert session.scalar(select(ProductActivity.id).where(ProductActivity.user_id==user_id)) is not None
            session.delete(session.get(Recipe,recipe_id))
            session.commit()
            assert session.scalar(select(ProductActivity.id).where(ProductActivity.user_id==user_id)) is None
    finally:
        if user_id is not None:
            with Session(engine) as session:
                user=session.get(User,user_id)
                if user:
                    session.delete(user)
                    session.commit()


def test_postgres_requested_range_persists_without_using_result_score():
    from app.models import OperationMetric
    from app.operation_report import settings_summary
    from test_operation_metrics import metric
    user_id=None
    try:
        with Session(engine) as session:
            user=User(email=f"range-{uuid4().hex}@example.test",password_salt="s",password_hash="h",profile=Profile(collect_statistics=True))
            session.add(user)
            session.flush()
            user_id=user.id
            recipe=Recipe(user_id=user_id,mode="from_products",title="Рис",requested_difficulty_min=1,requested_difficulty_max=3,
                          estimated_difficulty=4,personal_difficulty=5)
            session.add(recipe)
            record=metric(user_id=user_id,difficulty_min=1,difficulty_max=3)
            record.difficulty=None
            record.equipment="baking,pot"
            session.add(record)
            session.commit()
            recipe_id=recipe.id
        with Session(engine) as session:
            recipe=session.get(Recipe,recipe_id)
            assert (recipe.requested_difficulty_min,recipe.requested_difficulty_max)==(1,3)
            row=session.scalar(select(OperationMetric).where(OperationMetric.user_id==user_id))
            report=settings_summary([row])[0]
            assert (report.difficulty_ranges[0].minimum,report.difficulty_ranges[0].maximum)==(1,3)
            assert report.equipment=={"baking":1,"pot":1} and report.requests==1
    finally:
        if user_id is not None:
            with Session(engine) as session:
                user=session.get(User,user_id)
                if user:
                    session.delete(user)
                    session.commit()


def test_postgres_general_nutrition_choice_is_explicit_and_survives_new_session():
    from app.nutrition_api import EstimateRequest, NutritionItem
    from app.nutrition_store import save_settings, read_settings
    user_id=None
    try:
        with Session(engine) as session:
            user=User(email=f"nutrition-choice-{uuid4().hex}@example.test",password_salt="s",password_hash="h")
            session.add(user);session.flush()
            user_id=user.id
            recipe=Recipe(user_id=user_id,mode="from_products",title="Мясо",ingredients=[{"name":"мясо","quantity":"100 г"}])
            session.add(recipe);session.flush()
            recipe_id=recipe.id
            pending=save_settings(session,recipe,EstimateRequest(items=[NutritionItem(name="мясо",quantity="100 г")],servings=2))
            assert pending.result.complete is False and pending.result.items[0].candidate_ids
            assert recipe.nutrition_settings.kcal_per_serving is None
            saved=save_settings(session,recipe,EstimateRequest(items=[NutritionItem(name="мясо",quantity="100 г",food_id="usda:171767")],servings=2))
            assert saved.result.complete
            kcal=saved.result.per_serving.kcal
        with Session(engine) as session:
            recipe=session.get(Recipe,recipe_id)
            reopened=read_settings(recipe)
            assert reopened.items[0].food_id=="usda:171767" and reopened.result.per_serving.kcal==kcal
            assert recipe.ingredients==[{"name":"мясо","quantity":"100 г"}]
            assert recipe.nutrition_settings.kcal_per_serving==kcal
    finally:
        if user_id is not None:
            with Session(engine) as session:
                user=session.get(User,user_id)
                if user:
                    session.delete(user);session.commit()
