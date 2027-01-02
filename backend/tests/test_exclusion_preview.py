"""Предварительный разбор совпадает с действующими правилами и не выдаёт разрешения рецепту."""

from copy import deepcopy
from dataclasses import FrozenInstanceError

import pytest
from sqlalchemy import event

from app import exclusion_preview, exclusion_preview_api, main
from app.exclusion_preview import preview_exclusions
from app.exclusion_reference import exclusion_reference
from app.safety import ALIASES, EXCLUSION_GROUPS, check_exclusions, check_ingredients, resolve_exclusions
from test_api import auth, register

PATH = "/api/v1/food-exclusions/preview"


@pytest.mark.parametrize("values", [[], [" ", "\n"], ["орехи"], ["без миндаля и кешью"],
    ["овёс", "овсяная мука"], ["молоко", "молока"], ["без молока", "непонятный продукт"],
    ["молоко (яйцо)"], ["лосось или треска"], ["НЕ ДОБАВЛЯТЬ ЛУК"], ["сёмга", "греческого йогурта"]])
def test_projection_matches_actual_parser_and_check(values):
    original = deepcopy(values)
    rules = resolve_exclusions(values)
    result = preview_exclusions(values)
    assert tuple(item.name for item in result.items) == rules.names
    assert result.unknown == rules.unknown
    expanded = frozenset(name for item in result.items for name in (item.name, *item.also_excludes))
    assert expanded == rules.blocked and result.total_excluded == len(expanded)
    assert (result.status != "incomplete") == check_exclusions(values).allowed
    assert result.status == ("incomplete" if rules.unknown else "resolved" if rules.names else "empty")
    assert values == original


def test_every_canonical_name_and_its_group_are_the_same_rules_used_for_recipe_checking():
    before = deepcopy((ALIASES, EXCLUSION_GROUPS))
    for row in exclusion_reference():
        result = preview_exclusions([row.name])
        assert result.status == "resolved" and len(result.items) == 1 and result.items[0].name == row.name
        assert result.items[0].also_excludes == row.also_excludes
        for covered in (row.name, *row.also_excludes):
            assert check_ingredients([covered], [row.name]).allowed is False
    assert (ALIASES, EXCLUSION_GROUPS) == before
    with pytest.raises(FrozenInstanceError):
        result.total_excluded = 0


def test_specific_nuts_do_not_turn_into_a_general_nuts_ban():
    specific = preview_exclusions(["миндаль и кешью"])
    broad = preview_exclusions(["орехи"])
    assert [row.name for row in specific.items] == ["миндаль", "кешью"]
    assert any("арахис" in row.also_excludes for row in broad.items)
    assert all("арахис" not in row.also_excludes and row.name != "арахис" for row in specific.items)
    assert check_ingredients(["фундук"], ["миндаль и кешью"]).allowed is True


def test_public_api_returns_only_projection_and_never_uses_sql_or_provider(api_client, db_session, monkeypatch):
    account = register(api_client, "preview-owner@example.test")
    headers = auth(account["access_token"])
    assert api_client.put("/api/profile", headers=headers, json={"exclusions": ["миндаль"]}).status_code == 200
    old_profile = api_client.get("/api/profile", headers=headers).json()
    statements = []
    def observe(*args):
        statements.append(args[2])
    def forbidden(*args, **kwargs):
        pytest.fail("Разбор запретов не обращается к сессии, модели или почте")
    engine = db_session.get_bind()
    with monkeypatch.context() as scoped:
        scoped.setattr(main, "resolve_session", forbidden)
        scoped.setattr(main, "generator", object())
        event.listen(engine, "before_cursor_execute", observe)
        try:
            public = api_client.post(PATH, json={"exclusions": ["кешью"]})
            supplied_auth = api_client.post(PATH, headers=headers, json={"exclusions": ["кешью"]})
            invalid_auth = api_client.post(PATH, headers={"Authorization": "Bearer invalid"}, json={"exclusions": ["кешью"]})
        finally:
            event.remove(engine, "before_cursor_execute", observe)
    assert public.status_code == supplied_auth.status_code == invalid_auth.status_code == 200
    assert public.json() == supplied_auth.json() == invalid_auth.json()
    assert set(public.json()) == {"schema_version", "status", "items", "unknown", "total_excluded"}
    assert all(set(row) == {"name", "also_excludes"} for row in public.json()["items"])
    assert public.json()["items"][0]["name"] == "кешью"
    assert public.headers["Cache-Control"] == "no-store" and public.headers["X-Request-ID"]
    assert statements == []
    assert account["email"] not in public.text and account["access_token"] not in public.text
    assert api_client.get("/api/profile", headers=headers).json() == old_profile


def test_unknown_part_is_not_lost_and_generation_still_refuses_before_provider(api_client, monkeypatch):
    values = ["миндаль", "PRIVATE_UNKNOWN_PRODUCT"]
    response = api_client.post(PATH, json={"exclusions": values})
    assert response.status_code == 200
    assert response.json()["status"] == "incomplete" and response.json()["unknown"] == [values[1]]
    assert response.json()["items"][0]["name"] == "миндаль"
    monkeypatch.setattr(main, "generator", object())
    generated = api_client.post("/api/v1/recipes/generate", json={"mode": "from_products", "products": ["рис"], "exclusions": values})
    assert generated.status_code == 422


@pytest.mark.parametrize("body", [{"exclusions": "PRIVATE_INPUT"}, {"exclusions": [False]},
    {"exclusions": ["x" * 1001]}, {"exclusions": ["x"] * 91},
    {"exclusions": ["x" * 1000] * 10 + ["x"]}, {"exclusions": [], "profile": "PRIVATE_INPUT"}, {}])
def test_invalid_input_is_closed_and_not_echoed(api_client, body):
    response = api_client.post(PATH, json=body)
    assert response.status_code == 422 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "EXCLUSION_PREVIEW_INVALID"
    assert "PRIVATE_INPUT" not in response.text and "x" * 80 not in response.text


def test_empty_boundary_and_swagger(api_client):
    empty = api_client.post(PATH, json={"exclusions": []})
    assert empty.json() == {"schema_version": 1, "status": "empty", "items": [], "unknown": [], "total_excluded": 0}
    boundary = api_client.post(PATH, json={"exclusions": ["z" * 1000] * 10})
    assert boundary.status_code == 200 and boundary.json()["status"] == "incomplete"
    assert boundary.json()["unknown"] == ["z" * 1000]
    schema = api_client.get("/openapi.json").json()
    assert PATH in schema["paths"] and not schema["paths"][PATH]["post"].get("security")


@pytest.mark.parametrize("kind", ["source", "response"])
def test_broken_source_or_projection_does_not_become_empty_success(api_client, monkeypatch, kind):
    def broken(*args, **kwargs):
        if kind == "source":
            raise RuntimeError("PRIVATE_SOURCE_DETAIL")
        return object()
    monkeypatch.setattr(exclusion_preview_api, "preview_exclusions", broken)
    response = api_client.post(PATH, json={"exclusions": ["молоко"]})
    assert response.status_code == 503 and response.headers["Cache-Control"] == "no-store"
    assert response.json()["detail"]["code"] == "EXCLUSION_PREVIEW_UNAVAILABLE"
    assert "PRIVATE_SOURCE_DETAIL" not in response.text


def test_inconsistent_reference_is_not_returned_partially(monkeypatch):
    monkeypatch.setattr(exclusion_preview, "exclusion_reference", lambda: ())
    with pytest.raises(KeyError):
        preview_exclusions(["молоко"])
