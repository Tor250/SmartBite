"""API проверяет владельца, согласия и текущие исключения подбора из книги."""
from datetime import timedelta

import pytest
from sqlalchemy import event, select

from app import main, book_suggestions
from app.application import recipes as recipe_rules
from app.models import Profile, Recipe, RecipeRating, User, utc_now
from test_api import auth, register


@pytest.fixture
def own_book(api_client, db_session, monkeypatch):
    account = register(api_client, email="book-owner@example.test")
    user = db_session.scalar(select(User).where(User.email == "book-owner@example.test"))
    if user.profile is None:
        user.profile = Profile()
    user.profile.use_preferences = True
    user.profile.learn_from_feedback = True
    user.profile.save_history = True
    user.profile.preferences = []
    user.profile.exclusions = []
    user.profile.allergies = []
    db_session.commit()

    class NoExternalGenerator:
        def generate(self, *_):
            raise AssertionError("Подбор из книги не должен вызывать внешнюю модель")

    monkeypatch.setattr(main, "generator", NoExternalGenerator())
    return auth(account["access_token"]), user


def add_recipe(db, user, title="Рис", names=("рис",), *, saved=True, days=1, **rating):
    item = Recipe(user_id=user.id, mode="from_products", title=title, is_saved=saved,
                  created_at=utc_now() - timedelta(days=days), preparation_time_minutes=20,
                  ingredients=[{"name": name, "quantity": "100 г"} for name in names],
                  steps=[{"instruction": "Подготовьте " + ", ".join(names), "duration_minutes": 20}])
    db.add(item)
    db.flush()
    if rating:
        db.add(RecipeRating(user_id=user.id, recipe_id=item.id, **rating))
    db.commit()
    return item


def get_suggestions(client, headers, query=""):
    response = client.get("/api/recipes/recommendations" + query, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_book_endpoint_requires_verified_owner_and_valid_limit(api_client, own_book, db_session):
    headers, user = own_book
    assert api_client.get("/api/recipes/recommendations").status_code == 401
    for limit in ("0", "7", "1.5", "bad"):
        assert api_client.get("/api/recipes/recommendations?limit=" + limit, headers=headers).status_code == 422
    user.email_verified_at = None
    db_session.commit()
    assert api_client.get("/api/recipes/recommendations", headers=headers).status_code == 403


def test_new_account_has_honest_empty_book_and_private_cache_control(api_client, own_book):
    headers, _ = own_book
    response = api_client.get("/api/recipes/recommendations", headers=headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"items": [], "personalization_enabled": True, "considered": 0, "candidate_limit": 200}


def test_only_own_saved_recipes_are_candidates(api_client, own_book, db_session):
    headers, user = own_book
    saved = add_recipe(db_session, user, "Свой рис", liked=True)
    add_recipe(db_session, user, "Несохранённый рис", saved=False, liked=True)
    register(api_client, email="book-other@example.test")
    other = db_session.scalar(select(User).where(User.email == "book-other@example.test"))
    add_recipe(db_session, other, "Чужой рис", liked=True, taste_score=5)
    result = get_suggestions(api_client, headers)
    assert [i["recipe"]["id"] for i in result["items"]] == [saved.id]
    assert result["considered"] == 1
    assert "liked" in result["items"][0]["reasons"]


def test_explicit_negative_feedback_wins_and_disabled_feedback_is_not_used(api_client, own_book, db_session):
    headers, user = own_book
    good = add_recipe(db_session, user, "Любимый рис", liked=True, taste_score=5)
    bad = [
        add_recipe(db_session, user, "Неподходящий рис", suitable=False, liked=True, taste_score=5),
        add_recipe(db_session, user, "Нелюбимый рис", liked=False, taste_score=5),
        add_recipe(db_session, user, "Невкусный рис", liked=True, taste_score=2),
    ]
    assert [i["recipe"]["id"] for i in get_suggestions(api_client, headers)["items"]] == [good.id]
    response = api_client.put("/api/profile", headers=headers, json={
        "use_preferences": False, "learn_from_feedback": False, "save_history": False,
    })
    assert response.status_code == 200
    result = get_suggestions(api_client, headers, "?limit=6")
    assert result["personalization_enabled"] is False
    assert {i["recipe"]["id"] for i in result["items"]} == {good.id, *(i.id for i in bad)}
    assert all(i["reasons"] == ["saved"] for i in result["items"])


def test_taste_preferences_and_feedback_have_independent_switches(api_client, own_book, db_session):
    headers, user = own_book
    rice = add_recipe(db_session, user, "Рис", days=1, liked=True)
    tomato = add_recipe(db_session, user, "Томат", ("томат",), days=2)
    assert api_client.put("/api/profile", headers=headers, json={
        "preferences": ["томат"], "use_preferences": True, "learn_from_feedback": False,
    }).status_code == 200
    result = get_suggestions(api_client, headers)
    assert result["items"][0]["recipe"]["id"] == tomato.id
    assert result["items"][0]["reasons"] == ["preference_match"]
    assert all("liked" not in i["reasons"] for i in result["items"])
    assert api_client.put("/api/profile", headers=headers, json={
        "preferences": ["томат"], "use_preferences": False, "learn_from_feedback": True,
    }).status_code == 200
    result = get_suggestions(api_client, headers)
    assert result["items"][0]["recipe"]["id"] == rice.id
    assert "liked" in result["items"][0]["reasons"]
    assert all("preference_match" not in i["reasons"] for i in result["items"])


def test_recent_titles_respect_storage_consent_owner_and_seven_day_window(api_client, own_book, db_session, monkeypatch):
    headers, user = own_book
    add_recipe(db_session, user, "Книга рис")
    add_recipe(db_session, user, "Недавний рис", saved=False, days=2)
    add_recipe(db_session, user, "Старый рис", saved=False, days=8)
    add_recipe(db_session, user, "Будущий рис", saved=False, days=-1)
    register(api_client, email="history-other@example.test")
    other = db_session.scalar(select(User).where(User.email == "history-other@example.test"))
    add_recipe(db_session, other, "Чужой недавний рис", saved=False)
    calls = []
    original = book_suggestions.rank_saved_recipes

    def capture(*args, **kwargs):
        calls.append(kwargs["recent_titles"])
        return original(*args, **kwargs)

    monkeypatch.setattr(book_suggestions, "rank_saved_recipes", capture)
    get_suggestions(api_client, headers)
    assert set(calls[-1]) == {"Книга рис", "Недавний рис"}
    user.profile.save_history = False
    db_session.commit()
    get_suggestions(api_client, headers)
    assert calls[-1] == []
    user.profile.save_history = True
    user.profile.learn_from_feedback = False
    db_session.commit()
    get_suggestions(api_client, headers)
    assert calls[-1] == []


@pytest.mark.parametrize("change", ["ingredient", "title", "step", "unknown", "original", "allergy"])
def test_ranking_cannot_bypass_current_or_original_exclusions(api_client, own_book, db_session, change):
    headers, user = own_book
    allowed = add_recipe(db_session, user, "Рис без добавок")
    blocked = add_recipe(db_session, user, "Рис с добавками", liked=True, taste_score=5)
    user.profile.exclusions = ["молоко"]
    if change == "ingredient":
        blocked.ingredients = [{"name": "молоко", "quantity": "100 г"}]
        blocked.steps = ["Подготовьте молоко"]
    elif change == "title":
        blocked.title = "Рис с молоком"
    elif change == "step":
        blocked.steps = ["Добавьте молоко к рису"]
    elif change == "unknown":
        blocked.ingredients = [{"name": "неизвестный состав", "quantity": "100 г"}]
        blocked.steps = ["Подготовьте ингредиент"]
    elif change == "original":
        user.profile.exclusions = []
        blocked.request_exclusions = ["рис"]
    elif change == "allergy":
        user.profile.exclusions = []
        user.profile.allergies = ["молоко"]
        blocked.steps = ["Добавьте молоко к рису"]
    db_session.commit()
    result = get_suggestions(api_client, headers)
    assert [i["recipe"]["id"] for i in result["items"]] == [allowed.id]
    assert result["considered"] == 2


def test_unknown_exclusion_and_disabled_personalization_still_fail_closed(api_client, own_book, db_session):
    headers, user = own_book
    add_recipe(db_session, user, liked=True)
    user.profile.exclusions = ["неизвестное исключение"]
    user.profile.use_preferences = user.profile.learn_from_feedback = False
    db_session.commit()
    result = get_suggestions(api_client, headers)
    assert result["items"] == [] and result["considered"] == 1
    assert result["personalization_enabled"] is False


def test_broken_safety_check_returns_error_without_a_candidate(api_client, own_book, db_session, monkeypatch):
    headers, user = own_book
    add_recipe(db_session, user)

    def broken(*_):
        raise RuntimeError("synthetic-private-diagnostic")

    monkeypatch.setattr(recipe_rules, "check_ingredients", broken)
    response = api_client.get("/api/recipes/recommendations", headers=headers)
    assert response.status_code == 503
    assert "items" not in response.json()
    assert "synthetic-private-diagnostic" not in response.text


def test_deleted_recipe_and_cleared_preferences_are_not_reused(api_client, own_book, db_session):
    headers, user = own_book
    item = add_recipe(db_session, user, "Томат", ("томат",))
    user.profile.preferences = ["томат"]
    user.profile.learn_from_feedback = False
    db_session.commit()
    result = get_suggestions(api_client, headers)
    assert result["items"][0]["reasons"] == ["preference_match"]
    user.profile.preferences = []
    db_session.commit()
    assert get_suggestions(api_client, headers)["items"][0]["reasons"] == ["saved"]
    assert api_client.delete(f"/api/recipes/{item.id}", headers=headers).status_code == 204
    assert get_suggestions(api_client, headers)["items"] == []


def test_candidate_pool_is_bounded_before_ranking(api_client, own_book, db_session):
    headers, user = own_book
    user.profile.use_preferences = user.profile.learn_from_feedback = False
    old = add_recipe(db_session, user, "Старейший рис", days=500, liked=True, taste_score=5)
    for index in range(201):
        item = Recipe(user_id=user.id, mode="from_products", title=f"Рис вариант {index}", is_saved=True,
                      created_at=utc_now() - timedelta(minutes=index),
                      ingredients=[{"name": "рис", "quantity": "100 г"}],
                      steps=["Подготовьте рис"])
        db_session.add(item)
    db_session.commit()
    result = get_suggestions(api_client, headers)
    assert result["considered"] == result["candidate_limit"] == 200
    assert len(result["items"]) == 3
    assert old.id not in {i["recipe"]["id"] for i in result["items"]}


def test_medical_fields_and_statistics_do_not_become_ranking_signals(api_client, own_book, db_session):
    headers, user = own_book
    add_recipe(db_session, user)
    user.profile.conditions = ["synthetic-condition-private"]
    user.profile.medications = ["synthetic-medication-private"]
    user.profile.share_health_context = True
    user.profile.collect_statistics = False
    db_session.commit()
    response = api_client.get("/api/recipes/recommendations", headers=headers)
    assert response.status_code == 200
    assert "synthetic-condition-private" not in response.text
    assert "synthetic-medication-private" not in response.text


def test_waiting_book_validation_does_not_block_health(api_client, own_book, db_session, monkeypatch):
    import asyncio
    import threading

    import httpx

    headers, user = own_book
    add_recipe(db_session, user)
    entered = threading.Event()
    release = threading.Event()
    original = book_suggestions._passes_current_checks

    def slow_check(*args):
        entered.set()
        if not release.wait(5):
            raise AssertionError("Проверка не была освобождена")
        return original(*args)

    monkeypatch.setattr(book_suggestions, "_passes_current_checks", slow_check)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            task = asyncio.create_task(client.get("/api/recipes/recommendations", headers=headers))
            try:
                assert await asyncio.to_thread(entered.wait, 2)
                health = await asyncio.wait_for(client.get("/api/health"), timeout=1)
                assert health.status_code == 200
                assert not task.done()
            finally:
                release.set()
                results = await asyncio.gather(task, return_exceptions=True)
            assert not isinstance(results[0], BaseException)
            assert results[0].status_code == 200

    try:
        asyncio.run(scenario())
    finally:
        release.set()



def test_liked_own_recipe_promotes_another_saved_recipe_by_known_composition(
    api_client, own_book, db_session,
):
    headers, user = own_book
    user.profile.use_preferences = user.profile.save_history = False
    source = add_recipe(db_session, user, "Любимая курица", ("куриной грудки",), days=30, liked=True)
    similar = add_recipe(db_session, user, "Курица с томатом", ("курица", "томат"), days=20)
    unrelated = add_recipe(db_session, user, "Свежий рис", days=1)
    result = get_suggestions(api_client, headers)
    assert [item["recipe"]["id"] for item in result["items"]] == [source.id, similar.id, unrelated.id]
    assert result["items"][1]["reasons"] == ["similar_to_liked"]
    assert "similar_to_liked" not in result["items"][0]["reasons"]


def test_feedback_optout_performs_no_rating_query_and_returns_no_rating_signals(
    api_client, own_book, db_session,
):
    headers, user = own_book
    add_recipe(db_session, user, "Любимый рис", liked=True, taste_score=5)
    add_recipe(db_session, user, "Другой рис")
    user.profile.use_preferences = user.profile.learn_from_feedback = False
    db_session.commit()
    queries = []
    engine = db_session.get_bind()

    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        if RecipeRating.__tablename__ in statement.casefold():
            queries.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        result = get_suggestions(api_client, headers)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert queries == []
    assert result["personalization_enabled"] is False
    assert all(item["reasons"] == ["saved"] for item in result["items"])
    assert all(item["recipe"]["liked"] is None and item["recipe"]["taste_score"] is None
               for item in result["items"])


def test_other_owner_and_unsaved_likes_never_become_similarity_sources(
    api_client, own_book, db_session,
):
    headers, user = own_book
    user.profile.use_preferences = user.profile.save_history = False
    similar = add_recipe(db_session, user, "Свой рис", days=2)
    unrelated = add_recipe(db_session, user, "Свой томат", ("томат",), days=1)
    add_recipe(db_session, user, "Несохранённый источник", saved=False, liked=True, taste_score=5)
    register(api_client, email="similarity-other@example.test")
    other = db_session.scalar(select(User).where(User.email == "similarity-other@example.test"))
    add_recipe(db_session, other, "Синтетический чужой секрет", liked=True, taste_score=5)
    # Даже ошибочная связь чужой оценки со своим рецептом не является сигналом.
    db_session.add(RecipeRating(user_id=other.id, recipe_id=similar.id, liked=True, taste_score=5))
    db_session.commit()
    result = get_suggestions(api_client, headers)
    assert [item["recipe"]["id"] for item in result["items"]] == [unrelated.id, similar.id]
    assert all(item["reasons"] == ["saved"] for item in result["items"])
    assert "Синтетический чужой секрет" not in str(result)
    assert all(item["recipe"]["liked"] is None for item in result["items"])


def test_blocked_liked_recipe_is_not_a_similarity_source(api_client, own_book, db_session):
    headers, user = own_book
    user.profile.use_preferences = user.profile.save_history = False
    user.profile.exclusions = ["молоко"]
    add_recipe(db_session, user, "Заблокированный рис", ("рис", "молоко"), liked=True)
    similar = add_recipe(db_session, user, "Обычный рис", days=2)
    unrelated = add_recipe(db_session, user, "Свежий томат", ("томат",), days=1)
    result = get_suggestions(api_client, headers)
    assert [item["recipe"]["id"] for item in result["items"]] == [unrelated.id, similar.id]
    assert result["considered"] == 3
    assert all(item["reasons"] == ["saved"] for item in result["items"])


def test_cleared_like_and_deleted_source_stop_influencing_the_next_request(
    api_client, own_book, db_session,
):
    headers, user = own_book
    user.profile.use_preferences = user.profile.save_history = False
    source = add_recipe(db_session, user, "Источник рис", days=20, liked=True)
    similar = add_recipe(db_session, user, "Другой рис", days=2)
    add_recipe(db_session, user, "Свежий томат", ("томат",), days=1)

    def reasons_for_target():
        return next(item["reasons"] for item in get_suggestions(api_client, headers)["items"]
                    if item["recipe"]["id"] == similar.id)

    assert reasons_for_target() == ["similar_to_liked"]
    rating = db_session.scalar(select(RecipeRating).where(RecipeRating.recipe_id == source.id))
    rating.liked = None
    db_session.commit()
    assert reasons_for_target() == ["saved"]
    rating.liked = True
    db_session.commit()
    assert reasons_for_target() == ["similar_to_liked"]
    db_session.delete(source)
    db_session.commit()
    assert reasons_for_target() == ["saved"]


def test_equal_ranked_book_cards_include_a_different_composition_without_new_generation(
    api_client, own_book, db_session,
):
    headers, user = own_book
    assert api_client.put("/api/profile", headers=headers, json={
        "use_preferences": True, "learn_from_feedback": False, "save_history": False,
    }).status_code == 200
    tomato = add_recipe(db_session, user, "Томат", ("томат",), days=4)
    oldest = add_recipe(db_session, user, "Рис первый", days=3)
    middle = add_recipe(db_session, user, "Рис второй", days=2)
    newest = add_recipe(db_session, user, "Рис третий", days=1)
    result = get_suggestions(api_client, headers)
    assert [row["recipe"]["id"] for row in result["items"]] == [newest.id, tomato.id, middle.id]
    assert result["items"][1]["reasons"] == ["saved", "variety"]
    assert result["items"][0]["reasons"] == result["items"][2]["reasons"] == ["saved"]
    assert result["considered"] == 4
    assert oldest.id not in [row["recipe"]["id"] for row in result["items"]]
    assert "score" not in str(result["items"][1]["reasons"])


def test_disabled_personalization_restores_date_order_even_with_a_varied_book(
    api_client, own_book, db_session,
):
    headers, user = own_book
    tomato = add_recipe(db_session, user, "Томат", ("томат",), days=4)
    rice = [add_recipe(db_session, user, f"Рис {number}", days=4-number) for number in (1, 2, 3)]
    assert api_client.put("/api/profile", headers=headers, json={
        "use_preferences": False, "learn_from_feedback": False,
    }).status_code == 200
    result = get_suggestions(api_client, headers)
    assert result["personalization_enabled"] is False
    assert [row["recipe"]["id"] for row in result["items"]] == [item.id for item in reversed(rice)]
    assert tomato.id not in [row["recipe"]["id"] for row in result["items"]]
    assert all(row["reasons"] == ["saved"] for row in result["items"])


def test_diverse_alternative_cannot_bypass_current_exclusions(api_client, own_book, db_session):
    headers, user = own_book
    user.profile.learn_from_feedback = False
    user.profile.save_history = False
    user.profile.exclusions = ["томат"]
    db_session.commit()
    tomato = add_recipe(db_session, user, "Томат", ("томат",), days=4)
    rice = [add_recipe(db_session, user, f"Рис {number}", days=4-number) for number in (1, 2, 3)]
    result = get_suggestions(api_client, headers)
    assert {row["recipe"]["id"] for row in result["items"]} == {item.id for item in rice}
    assert tomato.id not in [row["recipe"]["id"] for row in result["items"]]
    assert all("variety" not in row["reasons"] for row in result["items"])


def test_foreign_diverse_alternative_is_never_considered(api_client, own_book, db_session):
    headers, user = own_book
    user.profile.learn_from_feedback = False
    user.profile.save_history = False
    db_session.commit()
    rice = [add_recipe(db_session, user, f"Рис {number}", days=4-number) for number in (1, 2, 3)]
    register(api_client, email="variety-other@example.test")
    other = db_session.scalar(select(User).where(User.email == "variety-other@example.test"))
    foreign = add_recipe(db_session, other, "Чужой томат", ("томат",), liked=True)
    result = get_suggestions(api_client, headers)
    assert {row["recipe"]["id"] for row in result["items"]} == {item.id for item in rice}
    assert foreign.id not in [row["recipe"]["id"] for row in result["items"]]
    assert result["considered"] == 3
    assert all("variety" not in row["reasons"] for row in result["items"])


def test_deleting_a_varied_card_recomputes_without_stale_explanation(api_client, own_book, db_session):
    headers, user = own_book
    user.profile.learn_from_feedback = False
    user.profile.save_history = False
    db_session.commit()
    tomato = add_recipe(db_session, user, "Томат", ("томат",), days=4)
    rice = [add_recipe(db_session, user, f"Рис {number}", days=4-number) for number in (1, 2, 3)]
    first = get_suggestions(api_client, headers)
    assert first["items"][1]["recipe"]["id"] == tomato.id
    assert "variety" in first["items"][1]["reasons"]
    db_session.delete(tomato)
    db_session.commit()
    second = get_suggestions(api_client, headers)
    assert [row["recipe"]["id"] for row in second["items"]] == [item.id for item in reversed(rice)]
    assert all("variety" not in row["reasons"] for row in second["items"])


def test_variety_reason_extends_the_closed_public_schema_without_exposing_scores():
    schemas = main.app.openapi()["components"]["schemas"]
    fields = schemas["BookRecommendationItem"]["properties"]
    assert set(fields) == {"recipe", "reasons"}
    assert fields["reasons"]["items"]["enum"] == [
        "liked", "high_taste", "preference_match", "similar_to_liked", "variety", "not_recent", "saved",
    ]
