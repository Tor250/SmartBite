"""Синтетический путь оценки → следующий подбор, без внешнего поставщика."""

from datetime import timedelta
import json

import pytest
from sqlalchemy import event, func, select

from app import main
from app.generator import DemoRecipeGenerator, RecipeDraft, RecipeIngredient, RecipeStep
from app.models import GenerationDiagnostic, Recipe, RecipeRating, utc_now
from test_api import auth, register


class CapturingGenerator(DemoRecipeGenerator):
    def __init__(self):
        self.seen = []

    def generate(self, mode, products, preferences, description):
        self.seen.append(list(preferences))
        return super().generate(mode, products, preferences, description)


def seed(db, user_id, title, *, liked=True, ingredients=("рис", "томат"), age=1, rating_age=0):
    recipe = Recipe(user_id=user_id, mode="from_products", title=title, is_saved=True,
                    created_at=utc_now() - timedelta(days=age),
                    ingredients=[dict(name=name, quantity="100 г") for name in ingredients],
                    steps=["Приготовьте рис."])
    db.add(recipe)
    db.flush()
    db.add(RecipeRating(user_id=user_id, recipe_id=recipe.id, liked=liked,
                        review="Синтетический текст, который не нужно отправлять генератору",
                        created_at=utc_now() - timedelta(minutes=rating_age)))
    db.commit()
    return recipe


def request(api_client, headers):
    return api_client.post("/api/recipes/generate", headers=headers, json={
        "mode": "from_products", "products": ["рис"], "preferences": ["разовое пожелание"],
        "ai_review_enabled": False,
    })


def test_positive_composition_and_recent_titles_reach_one_generation(api_client, db_session, monkeypatch):
    account = register(api_client, "idea-owner@example.test")
    headers = auth(account["access_token"])
    seed(db_session, account["user_id"], "Любимое синтетическое блюдо")
    api_client.put("/api/profile", headers=headers, json={"preferences": ["быстро"],
                   "use_preferences": True, "learn_from_feedback": True, "save_history": True})
    generator = CapturingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    before = db_session.scalar(select(func.count(Recipe.id)))
    response = request(api_client, headers)
    assert response.status_code == 200 and len(generator.seen) == 1
    preferences = generator.seen[0]
    assert "быстро" in preferences and "разовое пожелание" in preferences
    assert any("положительно оценённых" in item and "рис, томат" in item for item in preferences)
    assert any(item.startswith("Недавние подборы: Любимое синтетическое блюдо") for item in preferences)
    assert "Синтетический текст, который не нужно отправлять" not in str(preferences)
    assert db_session.scalar(select(func.count(Recipe.id))) == before + 1
    snapshot = db_session.scalar(select(GenerationDiagnostic.input_json).order_by(GenerationDiagnostic.id.desc()).limit(1))
    assert snapshot is not None
    recorded = str(json.loads(snapshot))
    assert "разовое пожелание" in recorded
    assert "Любимое синтетическое блюдо" not in recorded and "положительно оценённых" not in recorded


@pytest.mark.parametrize("use_preferences,learn", [(False, False), (True, False), (False, True), (True, True)])
def test_personalization_sources_remain_independent(api_client, db_session, monkeypatch, use_preferences, learn):
    account = register(api_client)
    headers = auth(account["access_token"])
    seed(db_session, account["user_id"], "Собственный источник")
    api_client.put("/api/profile", headers=headers, json={"preferences": ["острое"],
                   "use_preferences": use_preferences, "learn_from_feedback": learn, "save_history": True})
    generator = CapturingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    queries = []
    def record(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().lower().startswith("select"):
            queries.append(statement.lower())
    event.listen(db_session.bind, "before_cursor_execute", record)
    try:
        assert request(api_client, headers).status_code == 200
    finally:
        event.remove(db_session.bind, "before_cursor_execute", record)
    preferences = generator.seen[-1]
    assert ("острое" in preferences) is use_preferences
    assert ("Собственный источник" in str(preferences)) is learn
    assert any("Недавние подборы:" in item for item in preferences) is learn
    if not learn:
        assert not any("recipe_ratings" in statement for statement in queries)


def test_history_opt_out_keeps_ratings_but_does_not_read_recent_titles_or_store_recipe(api_client, db_session, monkeypatch):
    account = register(api_client)
    headers = auth(account["access_token"])
    seed(db_session, account["user_id"], "Оценённый источник")
    api_client.put("/api/profile", headers=headers, json={"learn_from_feedback": True, "save_history": False})
    generator = CapturingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    before = db_session.scalar(select(func.count(Recipe.id)))
    response = request(api_client, headers)
    assert response.status_code == 200 and response.json()["id"] is None
    assert "Оценённый источник" in str(generator.seen[-1])
    assert not any("Недавние подборы:" in item for item in generator.seen[-1])
    assert db_session.scalar(select(func.count(Recipe.id))) == before


def test_other_account_and_inconsistent_rating_ownership_do_not_enter_context(api_client, db_session, monkeypatch):
    first = register(api_client, "idea-a@example.test")
    second = register(api_client, "idea-b@example.test")
    seed(db_session, first["user_id"], "СВОЁ", ingredients=("рис",))
    foreign = seed(db_session, second["user_id"], "ЧУЖОЕ", ingredients=("сыр",))
    db_session.add(RecipeRating(user_id=first["user_id"], recipe_id=foreign.id, liked=True))
    db_session.commit()
    generator = CapturingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    assert request(api_client, auth(first["access_token"])).status_code == 200
    assert "СВОЁ" in str(generator.seen[-1])
    assert "ЧУЖОЕ" not in str(generator.seen[-1]) and "сыр" not in str(generator.seen[-1])


def test_sql_limits_feedback_and_recent_calendar_window(api_client, db_session):
    account = register(api_client)
    for i in range(11):
        seed(db_session, account["user_id"], f"Оценка {i}", age=8, rating_age=i,
             ingredients=("курица",) if i == 10 else ("рис", "томат"))
    now = utc_now()
    db_session.add_all([Recipe(user_id=account["user_id"], title=title, mode="from_products", created_at=at)
                        for title, at in [("Недавний", now - timedelta(days=1)),
                                          ("Слишком старый", now - timedelta(days=8)),
                                          ("Из будущего", now + timedelta(days=1))]])
    db_session.commit()
    context = main._feedback_preferences(db_session, account["user_id"], include_recent=True)
    assert "Оценка 10" not in str(context)
    assert "курица" not in str(context)
    recent = next(item for item in context if item.startswith("Недавние подборы:"))
    assert "Недавний" in recent and "Слишком старый" not in recent and "Из будущего" not in recent


def test_deleted_recipe_does_not_return_as_a_derived_preference(api_client, db_session, monkeypatch):
    account = register(api_client)
    headers = auth(account["access_token"])
    item = seed(db_session, account["user_id"], "Источник после удаления")
    generator = CapturingGenerator()
    monkeypatch.setattr(main, "generator", generator)
    assert request(api_client, headers).status_code == 200
    assert "Источник после удаления" in str(generator.seen[-1])
    assert api_client.delete(f"/api/recipes/{item.id}", headers=headers).status_code == 204
    assert request(api_client, headers).status_code == 200
    assert "Источник после удаления" not in str(generator.seen[-1])


def test_preferences_never_override_current_hard_exclusions(api_client, db_session, monkeypatch):
    account = register(api_client)
    headers = auth(account["access_token"])
    seed(db_session, account["user_id"], "Любимый томат")
    api_client.put("/api/profile", headers=headers, json={"exclusions": ["томат"]})
    class UnsafeGenerator(CapturingGenerator):
        def generate(self, *args):
            super().generate(*args)
            return RecipeDraft("Томат", [RecipeIngredient("томат", "100 г")], 5,
                               [RecipeStep("Нарежьте томат.", 5)], [], estimated_difficulty=2)
    generator = UnsafeGenerator()
    monkeypatch.setattr(main, "generator", generator)
    count = db_session.scalar(select(func.count(Recipe.id)))
    assert api_client.post("/api/recipes/generate", headers=headers, json={
        "mode": "from_products", "products": ["рис", "томат"], "ai_review_enabled": False,
    }).status_code == 422
    assert len(generator.seen) == 1
    assert db_session.scalar(select(func.count(Recipe.id))) == count
