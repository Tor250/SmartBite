"""Последовательности действий владельца книги через синтетический HTTP API и БД."""
import json

import pytest

from app import main
from app.generator import StructuredRecipeGenerator
from app.nutrition import OpenFoodFactsCatalog
from test_api import auth, register


SOURCE = {
    "mode": "from_products",
    "products": ["рис", "томат"],
    "preferences": ["быстро"],
    "exclusions": ["молоко"],
    "difficulty_min": 1,
    "difficulty_max": 5,
    "equipment": ["Плита"],
    "request_context": "Синтетический ужин на двоих",
}


class JourneyClient:
    """Поддельный JSON-поставщик: успешный ответ либо один обрыв соединения."""

    def __init__(self):
        self.calls = 0
        self.fail_next = False

    def request_json(self, _system_instruction, _input_json):
        self.calls += 1
        if self.fail_next:
            self.fail_next = False
            raise ConnectionError("synthetic transport failure")
        return json.dumps({
            "status": "recipe",
            "title": f"Рис с томатом, вариант {self.calls}",
            "ingredients": [{"name": "рис", "quantity": "100 г"},
                            {"name": "томат", "quantity": "100 г"}],
            "preparation_time_minutes": 20,
            "estimated_difficulty": 4,
            "steps": [{"instruction": "Промойте рис и сварите в кастрюле на плите 20 минут. "
                       "Нарежьте томат и смешайте с рисом.", "duration_minutes": 20}],
            "missing_products": [],
            "source_products": ["рис", "томат"],
        }, ensure_ascii=False)


@pytest.fixture
def journey_vendor(monkeypatch):
    client = JourneyClient()
    monkeypatch.setattr(main, "generator", StructuredRecipeGenerator(client))
    monkeypatch.setattr(main, "reviewer", None)

    def no_labels(*_args, **_kwargs):
        pytest.fail("Пользовательские сценарии не должны обращаться к внешним этикеткам.")

    monkeypatch.setattr(OpenFoodFactsCatalog, "get", no_labels)
    return client


def generate(client, headers):
    response = client.post("/api/recipes/generate", headers=headers, json=SOURCE)
    assert response.status_code == 200
    return response.json()


def page(client, headers, **params):
    response = client.get("/api/recipes/page", headers=headers, params=params)
    assert response.status_code == 200
    return response.json()


def ids(records):
    return {record["id"] for record in records}


def supplied(recipe):
    return {key: recipe[key] for key in (
        "title", "ingredients", "steps", "missing_products",
        "preparation_time_minutes", "estimated_difficulty",
    )}


def test_history_toggle_keeps_explicit_book_entries_without_backfilling_discarded_results(
    api_client, journey_vendor,
):
    headers = auth(register(api_client, "history-journey@example.test")["access_token"])
    assert api_client.put("/api/profile", headers=headers, json={"save_history": False}).status_code == 200
    discarded = generate(api_client, headers)
    chosen = generate(api_client, headers)
    assert discarded["id"] is None and chosen["id"] is None
    assert page(api_client, headers, kind="history")["total"] == 0

    saved = api_client.post("/api/recipes/import", headers=headers,
                            json={"source": SOURCE, "recipe": supplied(chosen)})
    assert saved.status_code == 201
    saved = saved.json()
    assert saved["is_saved"] is True and saved["id"] is not None
    assert saved["input_products"] == SOURCE["products"]
    assert saved["request_exclusions"] == SOURCE["exclusions"]
    assert journey_vendor.calls == 2

    assert api_client.put("/api/profile", headers=headers, json={"save_history": True}).status_code == 200
    automatic = generate(api_client, headers)
    assert automatic["id"] is not None and automatic["is_saved"] is False
    assert api_client.put("/api/profile", headers=headers, json={"save_history": False}).status_code == 200
    another_discarded = generate(api_client, headers)
    assert another_discarded["id"] is None

    history = page(api_client, headers, kind="history")
    book = page(api_client, headers, kind="saved")
    assert history["total"] == 2 and ids(history["items"]) == {saved["id"], automatic["id"]}
    assert ids(book["items"]) == {saved["id"]}
    assert not {discarded["title"], another_discarded["title"]} & {
        item["title"] for item in history["items"]
    }
    assert api_client.get("/api/profile", headers=headers).json()["save_history"] is False


def test_lost_save_ack_and_favorite_changes_preserve_metadata_and_owner_isolation_until_delete(
    api_client, journey_vendor, db_session,
):
    headers = auth(register(api_client, "book-owner-journey@example.test")["access_token"])
    other = auth(register(api_client, "book-other-journey@example.test")["access_token"])
    recipe = generate(api_client, headers)
    base = f"/api/recipes/{recipe['id']}"

    # Первый ответ мог потеряться после записи: повтор PUT не создаёт ещё один рецепт.
    assert api_client.put(base + "/save", headers=headers).status_code == 200
    repeated = api_client.put(base + "/save", headers=headers)
    assert repeated.status_code == 200 and repeated.json()["id"] == recipe["id"]
    assert page(api_client, headers, kind="history")["total"] == 1
    assert page(api_client, headers, kind="saved")["total"] == 1
    assert journey_vendor.calls == 1

    feedback = {"liked": True, "suitable": True, "taste_score": 5,
                "clarity_score": 4, "review": "Синтетический отзыв владельца"}
    assert api_client.put(base + "/rating", headers=headers, json=feedback).status_code == 200
    assert api_client.put(base + "/difficulty", headers=headers,
                          json={"personal_difficulty": 2}).status_code == 200
    nutrition_body = {
        "items": [dict(item, grams=150.0 if item["name"] == "рис" else 80.0)
                  for item in recipe["ingredients"]],
        "servings": 2,
    }
    nutrition = api_client.put(base + "/nutrition", headers=headers, json=nutrition_body)
    assert nutrition.status_code == 200 and nutrition.json()["result"]["complete"] is True
    nutrition = nutrition.json()
    share = api_client.post(base + "/share", headers=headers)
    assert share.status_code == 200
    public_path = share.json()["share_url"].removeprefix("http://test")

    removed = api_client.delete(base + "/save", headers=headers)
    assert removed.status_code == 200 and removed.json()["is_saved"] is False
    assert page(api_client, headers, kind="saved")["total"] == 0
    assert page(api_client, headers, kind="history")["total"] == 1
    assert api_client.get(public_path).status_code == 200
    for _ in range(2):
        assert api_client.put(base + "/save", headers=headers).status_code == 200
    db_session.expire_all()
    opened = api_client.get(base, headers=headers).json()
    assert opened["ingredients"] == recipe["ingredients"]
    assert opened["input_products"] == SOURCE["products"]
    assert opened["personal_difficulty"] == opened["effective_difficulty"] == 2
    assert opened["estimated_difficulty"] == 4
    assert all(opened[name] == value for name, value in feedback.items())
    assert api_client.get(base + "/nutrition", headers=headers).json() == nutrition

    attempts = [
        ("GET", base, None), ("PUT", base + "/save", None),
        ("DELETE", base + "/save", None), ("DELETE", base, None),
        ("PUT", base + "/rating", {"liked": False}),
        ("PUT", base + "/difficulty", {"personal_difficulty": 5}),
        ("GET", base + "/nutrition", None),
        ("PUT", base + "/nutrition", nutrition_body),
        ("POST", base + "/share", None), ("DELETE", base + "/share", None),
    ]
    for method, path, body in attempts:
        options = {"headers": other}
        if body is not None:
            options["json"] = body
        assert api_client.request(method, path, **options).status_code == 404
    assert page(api_client, other, kind="history")["total"] == 0
    assert api_client.get(base, headers=headers).json() == opened
    assert api_client.get(base + "/nutrition", headers=headers).json() == nutrition
    public = api_client.get(public_path).json()
    assert not {"review", "personal_difficulty", "input_products", "kcal_per_serving"} & public.keys()

    assert api_client.delete(base, headers=headers).status_code == 204
    assert api_client.get(base, headers=headers).status_code == 404
    assert api_client.get(base + "/nutrition", headers=headers).status_code == 404
    assert api_client.get(public_path).status_code == 404
    assert page(api_client, headers, kind="history")["total"] == 0
    assert page(api_client, headers, kind="saved")["total"] == 0
    assert journey_vendor.calls == 1


def test_filtered_pages_follow_personal_rating_unfavorite_and_delete_without_losing_history(
    api_client, journey_vendor,
):
    headers = auth(register(api_client, "pagination-journey@example.test")["access_token"])
    recipes = [generate(api_client, headers) for _ in range(3)]
    for recipe in recipes:
        assert api_client.put(f"/api/recipes/{recipe['id']}/save", headers=headers).status_code == 200
    query = dict(kind="saved", q="рис", mode="from_products",
                 difficulty_min=4, difficulty_max=4, time_max=20, page_size=1)
    first, second = page(api_client, headers, **query), page(api_client, headers, **query, page=2)
    assert first["total"] == second["total"] == first["pages"] == 3
    assert first["items"][0]["id"] == recipes[2]["id"]
    assert second["items"][0]["id"] == recipes[1]["id"]

    assert api_client.put(f"/api/recipes/{recipes[0]['id']}/difficulty", headers=headers,
                          json={"personal_difficulty": 2}).status_code == 200
    assert page(api_client, headers, **query)["total"] == 2
    assert api_client.delete(f"/api/recipes/{recipes[2]['id']}/save", headers=headers).status_code == 200
    remaining = page(api_client, headers, **query)
    obsolete_page = page(api_client, headers, **query, page=2)
    assert remaining["total"] == remaining["pages"] == 1
    assert remaining["items"][0]["id"] == recipes[1]["id"]
    assert obsolete_page["items"] == [] and obsolete_page["total"] == 1
    assert page(api_client, headers, kind="history")["total"] == 3

    assert api_client.delete(f"/api/recipes/{recipes[1]['id']}", headers=headers).status_code == 204
    assert page(api_client, headers, **query)["total"] == 0
    assert ids(page(api_client, headers, kind="history")["items"]) == {recipes[0]["id"], recipes[2]["id"]}
    assert page(api_client, headers, kind="saved")["total"] == 1


def test_provider_disconnect_and_retry_leave_existing_book_intact_and_add_only_one_success(
    api_client, journey_vendor,
):
    headers = auth(register(api_client, "recovery-journey@example.test")["access_token"])
    existing = generate(api_client, headers)
    assert api_client.put(f"/api/recipes/{existing['id']}/save", headers=headers).status_code == 200
    before = page(api_client, headers, kind="saved")
    journey_vendor.fail_next = True
    failed = api_client.post("/api/recipes/generate", headers=headers, json=SOURCE)
    assert failed.status_code == 503
    assert "title" not in failed.json()
    assert page(api_client, headers, kind="saved") == before
    assert ids(page(api_client, headers, kind="history")["items"]) == {existing["id"]}

    recovered = generate(api_client, headers)
    assert recovered["id"] != existing["id"]
    assert ids(page(api_client, headers, kind="history")["items"]) == {existing["id"], recovered["id"]}
    assert ids(page(api_client, headers, kind="saved")["items"]) == {existing["id"]}
    assert journey_vendor.calls == 3
