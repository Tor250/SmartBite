"""Публичный словарь соответствует действующим запретам и не читает данные людей."""
from copy import deepcopy
from dataclasses import FrozenInstanceError

import pytest
from sqlalchemy import event

from app import exclusion_reference_api, main
from app.exclusion_reference import exclusion_reference
from app.safety import (
    ALIASES, EXCLUSION_GROUPS, canonical_name, check_exclusions,
    check_ingredients, contains_excluded_name,
)


def test_reference_names_and_forms_roundtrip_through_actual_validation():
    before = deepcopy((ALIASES, EXCLUSION_GROUPS))
    entries = exclusion_reference()
    assert [row.name for row in entries] == sorted(ALIASES)
    assert len({row.name for row in entries}) == len(entries)
    for row in entries:
        assert row.aliases[0] == row.name
        assert set(row.aliases) == ALIASES[row.name]
        for alias in row.aliases:
            assert canonical_name(alias) == row.name
            assert check_exclusions([alias]).allowed
            denied = check_ingredients([alias], [row.name])
            assert not denied.allowed and "пищевое исключение" in denied.reason
        for covered in row.also_excludes:
            assert covered != row.name
            assert canonical_name(covered) == covered
            assert not check_ingredients([covered], [row.name]).allowed
            assert contains_excluded_name(covered, [row.name])
    assert (ALIASES, EXCLUSION_GROUPS) == before
    with pytest.raises(FrozenInstanceError):
        entries[0].name = "Изменённое имя"


def test_reference_explains_general_groups_without_inventing_clinical_rules():
    rows = {row.name: row for row in exclusion_reference()}
    assert set(rows["молоко"].also_excludes) == {
        "йогурт", "греческий йогурт", "кефир", "сыр", "творог", "сметана", "сливочное масло",
        "моцарелла", "пармезан", "рикотта", "фета", "брынза", "сулугуни", "чеддер",
        "адыгейский сыр", "творожный сыр", "сливочный сыр", "ряженка", "простокваша",
        "сливки", "молочная сыворотка", "топлёное масло",
    }
    assert set(rows["рыба"].also_excludes) == {
        "лосось", "минтай", "треска", "форель", "горбуша", "кета", "тунец", "скумбрия",
        "сельдь", "судак", "щука", "карп", "хек", "палтус", "камбала", "дорадо", "сибас",
    }
    assert rows["йогурт"].also_excludes == ("греческий йогурт",)
    assert rows["греческий йогурт"].also_excludes == ()
    assert rows["минтай"].also_excludes == rows["треска"].also_excludes == ()
    assert "диабет" not in rows and "антибиотик" not in rows and "без глютена" not in rows
    for name in ("греческий йогурт Teos 2%", "неизвестный соус", "треска/минтай"):
        assert not check_exclusions([name]).allowed
        assert not check_ingredients([name], ["лук"]).allowed


def test_public_api_has_no_database_provider_auth_or_profile_dependency(api_client, db_session, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("Просмотр словаря не должен вызывать генератор")
    monkeypatch.setattr(main.generator, "generate", forbidden)
    sql_calls = []
    bind = db_session.get_bind()
    def observe(*_args):
        sql_calls.append(True)
    event.listen(bind, "before_cursor_execute", observe)
    try:
        response = api_client.get("/api/v1/food-exclusions", headers={"Authorization": "Bearer synthetic-unused-token"})
    finally:
        event.remove(bind, "before_cursor_execute", observe)
    assert response.status_code == 200 and not sql_calls
    assert response.headers["cache-control"] == "no-store"
    result = response.json()
    assert set(result) == {"schema_version", "total", "items"}
    assert result["schema_version"] == 1 and result["total"] == len(result["items"]) == len(ALIASES)
    for row in result["items"]:
        assert set(row) == {"name", "aliases", "also_excludes"}
        assert isinstance(row["name"], str)
        assert row["name"] in row["aliases"]
    assert api_client.get("/api/v1/food-exclusions").json() == result


@pytest.mark.parametrize("broken", ["exception", "empty", "malformed"])
def test_catalog_failure_is_not_an_empty_success_or_raw_error(api_client, monkeypatch, broken):
    def fail():
        if broken == "exception":
            raise RuntimeError("PRIVATE_SYNTHETIC_DIAGNOSTIC")
        if broken == "empty":
            return ()
        return (object(),)
    monkeypatch.setattr(exclusion_reference_api, "exclusion_reference", fail)
    response = api_client.get("/api/v1/food-exclusions")
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == "EXCLUSION_REFERENCE_UNAVAILABLE"
    assert "PRIVATE_SYNTHETIC_DIAGNOSTIC" not in response.text
    assert "items" not in response.json()


def test_public_contract_is_readonly_and_contains_only_reference_fields(api_client):
    document = api_client.get("/openapi.json").json()
    path = document["paths"]["/api/v1/food-exclusions"]
    assert set(path) == {"get"}
    assert not path["get"].get("security") and not path["get"].get("parameters")
    response_schema = document["components"]["schemas"]["ExclusionReferenceResponse"]
    assert set(response_schema["properties"]) == {"schema_version", "total", "items"}
    entry_schema = document["components"]["schemas"]["ExclusionEntryResponse"]
    assert set(entry_schema["properties"]) == {"name", "aliases", "also_excludes"}
