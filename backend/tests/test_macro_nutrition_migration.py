"""Обратимая миграция БЖУ: прежние снимки и точность сохраняются."""
import importlib.util
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from app.database import engine as runtime_engine
from app.nutrition import estimate
from app.nutrition_api import labels

REVISION = "a79d02c6e418"
PARENT = "f64a08c2d913"
MACROS = ("protein", "fat", "carbs")


@pytest.fixture(params=["sqlite", "postgresql"])
def migration_database(request, tmp_path, monkeypatch):
    schema = None
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 'macro-migration.db'}"
    else:
        if runtime_engine.dialect.name != "postgresql":
            pytest.skip("Нужна изолированная PostgreSQL")
        schema = "macro_migration_" + uuid4().hex
        with runtime_engine.begin() as connection:
            connection.exec_driver_sql('CREATE SCHEMA "' + schema + '"')
        url = runtime_engine.url.update_query_dict({"options": "-csearch_path=" + schema}).render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config("alembic.ini")
    config.attributes["configure_logger"] = False
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    separate = sa.create_engine(url)
    try:
        yield config, separate
    finally:
        separate.dispose()
        if schema:
            with runtime_engine.begin() as connection:
                connection.exec_driver_sql('DROP SCHEMA "' + schema + '" CASCADE')


def snapshot_tables(connection):
    return {name: connection.execute(sa.text("SELECT * FROM " + name + " ORDER BY recipe_id, position")).all()
            for name in ("recipe_ingredients", "recipe_nutrition_items")}


def seed_previous_schema(connection):
    connection.execute(sa.text("INSERT INTO users (id,email,password_salt,password_hash,created_at) "
        "VALUES (1,'macro-migration@example.test','synthetic','synthetic','2026-12-20 12:00:00')"))
    # Более 200 полных расчётов проверяют переход между пакетами backfill.
    expected = {}
    for identity in range(1, 214):
        connection.execute(sa.text("INSERT INTO recipes (id,user_id,mode,is_saved,title,created_at) "
            "VALUES (:id,1,'from_products',true,'Синтетический рис','2026-12-20 12:00:00')"), {"id": identity})
        items = [dict(name="рис", quantity=None, grams=33.3,
                      label=dict(name="Старая этикетка", kcal=180.0, protein=15.25, fat=0.15, carbs=20.05)),
                 dict(name="томат", quantity=None, grams=10.05,
                      label=dict(name="Другая этикетка", kcal=200.0, protein=3.35, fat=1.75, carbs=0.45))]
        if identity == 206:
            for item in items:
                item["label"].update(kcal=0.0, protein=0.0, fat=0.0, carbs=0.0)
        facts = estimate(items, 3, labels)["per_serving"]
        saved_kcal = facts["kcal"] if identity != 207 else None
        if identity == 208:
            saved_kcal += 1
        connection.execute(sa.text("INSERT INTO recipe_nutrition_settings (recipe_id,servings,kcal_per_serving) VALUES (:id,3,:kcal)"),
                           {"id": identity, "kcal": saved_kcal})
        for position, item in enumerate(items):
            if identity == 213:
                continue
            connection.execute(sa.text("INSERT INTO recipe_ingredients (recipe_id,position,name,quantity) VALUES (:id,:position,:name,NULL)"),
                               {"id": identity, "position": position, "name": item["name"]})
            if identity == 209 and position == 1:
                continue
            values = dict(item["label"])
            values["grams"] = item["grams"]
            if identity == 210 and position == 1:
                values["grams"] = None
            if identity == 211 and position == 0:
                values["protein"] = None
            if identity == 212:
                values["fat"] = -1.0
            connection.execute(sa.text("INSERT INTO recipe_nutrition_items "
                "(recipe_id,position,food_id,grams,product_name,kcal,protein,fat,carbs,source,kind) "
                "VALUES (:id,:position,'manual',:grams,:name,:kcal,:protein,:fat,:carbs,'Исходный снимок','label')"),
                {"id": identity, "position": position, **values})
        if identity <= 206:
            expected[identity] = tuple(facts[key] for key in MACROS)
    return expected


def test_upgrade_uses_only_complete_snapshots_and_downgrade_preserves_original_data(migration_database):
    config, separate = migration_database
    command.upgrade(config, PARENT)
    with separate.begin() as connection:
        expected = seed_previous_schema(connection)
        before = snapshot_tables(connection)
        old_settings = connection.execute(sa.text("SELECT recipe_id,servings,kcal_per_serving FROM recipe_nutrition_settings ORDER BY recipe_id")).all()
    command.upgrade(config, REVISION)
    with separate.begin() as connection:
        assert snapshot_tables(connection) == before
        assert connection.execute(sa.text("SELECT recipe_id,servings,kcal_per_serving FROM recipe_nutrition_settings ORDER BY recipe_id")).all() == old_settings
        rows = connection.execute(sa.text("SELECT recipe_id,protein_per_serving,fat_per_serving,carbs_per_serving FROM recipe_nutrition_settings ORDER BY recipe_id")).all()
        assert {row.recipe_id: tuple(row[1:]) for row in rows if row.recipe_id in expected} == expected
        assert all(tuple(row[1:]) == (None, None, None) for row in rows if row.recipe_id not in expected)
        assert expected[206] == (0.0, 0.0, 0.0)
        names = {value["name"] for value in sa.inspect(connection).get_check_constraints("recipe_nutrition_settings")}
        assert {"ck_nutrition_macros_complete", *("ck_nutrition_" + key for key in MACROS)} <= names
        for key in MACROS:
            for bad in (-1, 400001):
                with pytest.raises(IntegrityError):
                    with connection.begin_nested():
                        connection.execute(sa.text("UPDATE recipe_nutrition_settings SET " + key + "_per_serving=:bad WHERE recipe_id=1"), {"bad": bad})
        with pytest.raises(IntegrityError):
            with connection.begin_nested():
                connection.execute(sa.text("UPDATE recipe_nutrition_settings SET fat_per_serving=NULL WHERE recipe_id=1"))
    # Backfill и ограничения проверены на своей ревизии; всю ORM-схему сравниваем с текущей вершиной.
    command.upgrade(config, "head")
    command.check(config)
    command.downgrade(config, PARENT)
    with separate.connect() as connection:
        assert snapshot_tables(connection) == before
        assert connection.execute(sa.text("SELECT recipe_id,servings,kcal_per_serving FROM recipe_nutrition_settings ORDER BY recipe_id")).all() == old_settings
        columns = {column["name"] for column in sa.inspect(connection).get_columns("recipe_nutrition_settings")}
        assert not {key + "_per_serving" for key in MACROS} & columns
    command.upgrade(config, REVISION)
    command.upgrade(config, "head")
    command.check(config)
    with separate.begin() as connection:
        if separate.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.execute(sa.text("DELETE FROM users WHERE id=1"))
        assert connection.execute(sa.text("SELECT COUNT(*) FROM recipe_nutrition_settings")).scalar_one() == 0
        assert connection.execute(sa.text("SELECT COUNT(*) FROM recipe_nutrition_items")).scalar_one() == 0


def test_migration_arithmetic_refuses_ambiguous_or_invalid_old_snapshots():
    path = Path(__file__).parents[1] / "migrations/versions/a79d02c6e418_nutrition_macronutrients.py"
    spec = importlib.util.spec_from_file_location("macro_migration_unit", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    good = dict(food_id="manual", product_name="Старая этикетка", grams=100.0,
                kcal=200.0, protein=20.0, fat=0.0, carbs=15.0)
    assert module._per_serving(2, 100.0, [good]) == dict(protein_per_serving=10.0, fat_per_serving=0.0, carbs_per_serving=7.5)
    for servings in (0, 21, True, 2.5):
        assert module._per_serving(servings, 100.0, [good]) is None
    assert module._per_serving(2, 100.0, []) is None
    assert module._per_serving(2, 100.0, [good] * 41) is None
    for key, value in [("grams", None), ("grams", 0), ("grams", 10001), ("grams", float("inf")),
                       ("food_id", None), ("product_name", ""), ("kcal", 1001), ("protein", -1),
                       ("fat", float("nan")), ("carbs", "20")]:
        assert module._per_serving(2, 100.0, [{**good, key: value}]) is None
