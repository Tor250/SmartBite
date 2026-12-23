"""Синтетическое хранилище своих этикеток: SQL-границы, dedup и отсутствие записи."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import saved_labels
from app.database import Base
from app.models import Recipe, RecipeNutritionItem, RecipeNutritionSettings, User
from app.saved_labels import saved_label_list

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
LABEL = dict(food_id="manual", product_name="Мой греческий йогурт", kcal=60.0, protein=8.0, fat=2.0, carbs=3.0,
             source="Этикетка — данные пользователя", source_url=None, kind="label", grams=125.0)


@pytest.fixture
def local_db():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    event.listen(engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    try:
        with Session(engine, autoflush=True, expire_on_commit=False) as db:
            yield db
    finally:
        engine.dispose()


def make_owner(db, suffix):
    user = User(email=f"saved-label-{suffix}@example.test", password_salt="synthetic", password_hash="synthetic")
    db.add(user)
    db.flush()
    return user.id


def make_recipe(db, user_id, *, labels=None, created_at=NOW):
    rows = labels if labels is not None else []
    record = Recipe(user_id=user_id, mode="from_products", title="Синтетический рецепт", created_at=created_at,
                    ingredients=[{"name": f"Ингредиент {i}", "quantity": "100 г"} for i in range(max(1, len(rows)))])
    if labels is not None:
        record.nutrition_settings = RecipeNutritionSettings(servings=3, items=[
            RecipeNutritionItem(position=i, **{**LABEL, **changes}) for i, changes in enumerate(rows)
        ])
    db.add(record)
    db.flush()
    return record


def test_empty_is_not_an_invented_label(local_db):
    user = make_owner(local_db, "empty")
    local_db.commit()
    value = saved_label_list(local_db, user_id=user)
    assert value.items == () and value.limited is False
    assert value.nutrient_basis == "100g" and value.recipe_limit == 200 and value.item_limit == 20


def test_only_manual_and_owner_precede_recipe_cap(local_db, monkeypatch):
    user, other = make_owner(local_db, "owner"), make_owner(local_db, "foreign")
    old = make_recipe(local_db, user, labels=[dict(product_name="Своя первая")], created_at=NOW - timedelta(days=1))
    wanted = make_recipe(local_db, user, labels=[dict(product_name="Своя вторая")])
    for i in range(5):
        make_recipe(local_db, other, labels=[dict(product_name="PRIVATE_FOREIGN")], created_at=NOW + timedelta(minutes=i))
        make_recipe(local_db, user, labels=[dict(food_id="off:12345678", product_name="PRIVATE_OFF")], created_at=NOW + timedelta(minutes=i))
        make_recipe(local_db, user, labels=[dict(food_id="ru:synthetic", product_name="PRIVATE_CATALOG")], created_at=NOW + timedelta(minutes=i))
        make_recipe(local_db, user, created_at=NOW + timedelta(minutes=i))
    local_db.commit()
    monkeypatch.setattr(saved_labels, "MAX_RECIPES", 2)
    value = saved_label_list(local_db, user_id=user)
    assert [row.key for row in value.items] == [f"{wanted.id}:0", f"{old.id}:0"]
    assert [row.name for row in value.items] == ["Своя вторая", "Своя первая"]
    assert value.recipe_limit == 2 and value.limited is False


def test_recipe_cap_and_item_cap_are_separate_and_ties_are_stable(local_db, monkeypatch):
    user = make_owner(local_db, "cap")
    records = [make_recipe(local_db, user, labels=[dict(product_name=f"Этикетка {i}")]) for i in range(3)]
    local_db.commit()
    monkeypatch.setattr(saved_labels, "MAX_RECIPES", 2)
    value = saved_label_list(local_db, user_id=user)
    assert [row.key for row in value.items] == [f"{records[2].id}:0", f"{records[1].id}:0"]
    assert value.limited is True
    monkeypatch.setattr(saved_labels, "MAX_RECIPES", 200)
    monkeypatch.setattr(saved_labels, "MAX_ITEMS", 1)
    value = saved_label_list(local_db, user_id=user)
    assert value.item_limit == 1 and len(value.items) == 1 and value.items[0].key == f"{records[2].id}:0"
    assert value.limited is True


def test_dedup_needs_name_and_all_four_values_and_prefers_newer_recipe(local_db):
    user = make_owner(local_db, "dedup")
    make_recipe(local_db, user, labels=[dict(product_name="  МОЙ   ЙОГУРТ Ё ")], created_at=NOW - timedelta(days=1))
    latest = make_recipe(local_db, user, labels=[dict(product_name="мой йогурт е"), dict(product_name="мой йогурт е"),
                                              dict(product_name="мой йогурт е", protein=9.0),
                                              dict(product_name="Другой продукт")])
    local_db.commit()
    value = saved_label_list(local_db, user_id=user)
    assert [row.key for row in value.items] == [f"{latest.id}:0", f"{latest.id}:2", f"{latest.id}:3"]
    assert value.items[0].recipe_created_at == NOW and value.items[1].protein == 9.0
    assert value.limited is False


def test_search_precedes_result_limit_but_keeps_declared_recipe_cohort(local_db, monkeypatch):
    user = make_owner(local_db, "search")
    wanted = make_recipe(local_db, user, labels=[dict(product_name="Мой йогурт 2%")])
    make_recipe(local_db, user, labels=[dict(product_name="Творог")])
    make_recipe(local_db, user, labels=[dict(product_name="Сыр")])
    local_db.commit()
    monkeypatch.setattr(saved_labels, "MAX_ITEMS", 1)
    result = saved_label_list(local_db, user_id=user, query="  ЙОГУРТ 2% ")
    assert result.items[0].key == f"{wanted.id}:0" and result.limited is False and result.has_sources is True
    assert saved_label_list(local_db, user_id=user, query="_").items == ()
    monkeypatch.setattr(saved_labels, "MAX_RECIPES", 2)
    limited = saved_label_list(local_db, user_id=user, query="йогурт")
    assert limited.items == () and limited.limited is True and limited.has_sources is True


def test_zero_is_complete_data_not_missing_and_mass_is_not_exported(local_db):
    user = make_owner(local_db, "zero")
    record = make_recipe(local_db, user, labels=[dict(kcal=0.0, protein=0.0, fat=0.0, carbs=0.0)])
    local_db.commit()
    value = saved_label_list(local_db, user_id=user).items[0]
    assert value.key == f"{record.id}:0" and (value.kcal, value.protein, value.fat, value.carbs) == (0, 0, 0, 0)
    assert not hasattr(value, "grams") and not hasattr(value, "servings") and not hasattr(value, "source_url")


@pytest.mark.parametrize("changes", [
    dict(kcal=None), dict(kcal=-1), dict(kcal=1001), dict(protein=101), dict(fat=float("inf")),
    dict(carbs=float("nan")), dict(product_name="  "), dict(product_name=None), dict(product_name="я" * 201),
])
def test_invalid_stored_data_is_not_guessed_or_converted_to_zero(local_db, changes):
    user = make_owner(local_db, "invalid")
    make_recipe(local_db, user, labels=[changes])
    local_db.commit()
    with pytest.raises(ValueError):
        saved_label_list(local_db, user_id=user)


def test_read_only_no_autoflush_commit_or_private_extra_projection(local_db, monkeypatch):
    user = make_owner(local_db, "readonly")
    record = make_recipe(local_db, user, labels=[dict(product_name="Сохранённое имя")])
    local_db.commit()
    row = record.nutrition_settings.items[0]
    row.product_name = "Не должно сохраняться"
    projections = []
    def observe(execution):
        if execution.is_select:
            projections.append(set(execution.statement.selected_columns.keys()))
    event.listen(local_db, "do_orm_execute", observe)
    local_db.connection().exec_driver_sql("PRAGMA query_only=ON")
    monkeypatch.setattr(local_db, "commit", lambda: pytest.fail("Чтение не коммитится"))
    try:
        value = saved_label_list(local_db, user_id=user)
        assert value.items[0].name == "Сохранённое имя" and row in local_db.dirty
        assert projections and all(not keys & {"grams", "servings", "source", "source_url", "user_id", "email", "title"}
                                   for keys in projections)
    finally:
        local_db.connection().exec_driver_sql("PRAGMA query_only=OFF")
        event.remove(local_db, "do_orm_execute", observe)


def test_edit_and_recipe_deletion_are_visible_without_a_derived_cache(local_db):
    user = make_owner(local_db, "changes")
    record = make_recipe(local_db, user, labels=[{}])
    local_db.commit()
    assert saved_label_list(local_db, user_id=user).items[0].kcal == 60
    record.nutrition_settings.items[0].kcal = 70
    local_db.commit()
    assert saved_label_list(local_db, user_id=user).items[0].kcal == 70
    local_db.delete(record)
    local_db.commit()
    assert saved_label_list(local_db, user_id=user).items == ()


@pytest.mark.parametrize("user_id", [0, -1, True, "1", None])
def test_invalid_owner_is_rejected_before_database(user_id):
    with pytest.raises(ValueError):
        saved_label_list(object(), user_id=user_id)


@pytest.mark.parametrize("query", [None, [], True, "я" * 201])
def test_invalid_query_does_not_start_a_database_read(query):
    with pytest.raises(ValueError):
        saved_label_list(object(), user_id=1, query=query)


@pytest.mark.parametrize("name,value", [("MAX_RECIPES", 0), ("MAX_RECIPES", 201), ("MAX_RECIPES", True),
                                       ("MAX_ITEMS", 0), ("MAX_ITEMS", 21), ("MAX_ITEMS", "2")])
def test_invalid_limits_do_not_start_a_query(monkeypatch, name, value):
    monkeypatch.setattr(saved_labels, name, value)
    with pytest.raises(ValueError):
        saved_label_list(object(), user_id=1)
