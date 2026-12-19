"""Регрессия КБЖУ для буквальных названий, пришедших из свободного ввода."""
import ast
from pathlib import Path

import pytest

from app.nutrition import BY_ID, resolve_product


@pytest.mark.parametrize("name,food_id", [
    ("куриной грудки", "usda:171077"),
    ("куриную грудку", "usda:171077"),
    ("куриной грудкой", "usda:171077"),
    ("куриного филе", "usda:171077"),
    ("куриным филе", "usda:171077"),
    ("белого риса", "usda:168877"),
    ("белым рисом", "usda:168877"),
])
def test_reviewed_case_forms_resolve_to_the_existing_exact_product(name, food_id):
    result = resolve_product(name)
    assert result["match_status"] == "matched"
    assert result["product"]["id"] == food_id


def test_new_spellings_do_not_choose_a_meat_type_or_change_cooked_state():
    assert resolve_product("мясо")["match_status"] == "needs_choice"
    assert resolve_product("курица")["match_status"] == "needs_choice"
    assert resolve_product("запечённая куриная грудка")["product"]["id"] == "usda:171477"
    assert resolve_product("варёный рис")["product"]["id"] == "usda:168878"
    assert resolve_product("куриной грудки неизвестного состава")["product"] is None


def test_generated_live_ingredient_spellings_produce_a_complete_estimate(api_client):
    response = api_client.post("/api/nutrition/estimate", json={
        "items": [{"name": name, "grams": 100.0} for name in ["куриной грудки", "риса", "морковка"]],
        "servings": 1,
    })
    assert response.status_code == 200
    result = response.json()
    assert result["complete"] is True
    assert [item["food_id"] for item in result["items"]] == ["usda:171077", "usda:168877", "usda:170393"]
    assert result["per_serving"] is not None
    assert result["total"]["kcal"] > 0


def test_reviewed_aliases_remain_reproducible_by_the_catalog_importer():
    root = Path(__file__).resolve().parents[2]
    tree = ast.parse((root / "scripts/import_usda_catalog.py").read_text())
    selected = next(ast.literal_eval(node.value) for node in tree.body
                    if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == "SELECTED" for target in node.targets))
    for code, _name, aliases in selected:
        assert BY_ID[f"usda:{code}"]["aliases"] == aliases
