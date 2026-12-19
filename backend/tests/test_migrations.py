import json

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


def _alembic_config(database_url: str) -> Config:
    config = Config("alembic.ini")
    # fileConfig() из Alembic заменил бы глобальные обработчики журналирования pytest.
    config.attributes["configure_logger"] = False
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def test_normalization_migration_preserves_existing_data(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'migration.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = _alembic_config(database_url)
    command.upgrade(config, "c4b92e6f78ad")

    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text("""
                INSERT INTO users (id, email, password_salt, password_hash, created_at)
                VALUES (1, 'migration@example.test', 'salt', 'hash', '2026-10-12 12:00:00')
            """)
        )
        connection.execute(
            text("""
                INSERT INTO profiles (id, user_id, preferences, exclusions)
                VALUES (1, 1, :preferences, :exclusions)
            """),
            {"preferences": json.dumps(["вегетарианское", "острое"]), "exclusions": json.dumps(["арахис"])},
        )
        connection.execute(
            text("""
                INSERT INTO recipes (
                    id, user_id, mode, is_saved, input_products, description, title,
                    ingredients, preparation_time_minutes, steps, missing_products, created_at
                ) VALUES (
                    1, 1, 'from_products', 1, :input_products, NULL, 'Суп', :ingredients,
                    NULL, :steps, :missing_products, '2026-10-12 12:00:00'
                )
            """),
            {
                "input_products": json.dumps(["картофель", "морковь"]),
                "ingredients": json.dumps([
                    {"name": "картофель", "quantity": "2 шт."},
                    {"name": "морковь", "quantity": "1 шт."},
                    "соль",
                ]),
                "steps": json.dumps([
                    {"instruction": "Нарезать овощи.", "duration_minutes": 5},
                    {"instruction": "Сварить суп.", "duration_minutes": 20},
                    "Добавить соль.",
                ]),
                "missing_products": json.dumps(["укроп"]),
            },
        )
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT kind, position, value FROM profile_settings ORDER BY kind, position")
        ).all() == [
            ("exclusion", 0, "арахис"),
            ("preference", 0, "вегетарианское"),
            ("preference", 1, "острое"),
        ]
        assert connection.execute(
            text("SELECT position, name FROM recipe_input_products ORDER BY position")
        ).all() == [(0, "картофель"), (1, "морковь")]
        assert connection.execute(
            text("SELECT position, name, quantity FROM recipe_ingredients ORDER BY position")
        ).all() == [(0, "картофель", "2 шт."), (1, "морковь", "1 шт."), (2, "соль", None)]
        assert connection.execute(
            text("SELECT position, instruction, duration_minutes FROM recipe_steps ORDER BY position")
        ).all() == [
            (0, "Нарезать овощи.", 5),
            (1, "Сварить суп.", 20),
            (2, "Добавить соль.", None),
        ]
        assert connection.execute(
            text("SELECT position, name FROM recipe_missing_products ORDER BY position")
        ).all() == [(0, "укроп")]
        assert "preferences" not in {column["name"] for column in inspect(connection).get_columns("profiles")}
        assert "ingredients" not in {column["name"] for column in inspect(connection).get_columns("recipes")}
        assert "share_token" in {column["name"] for column in inspect(connection).get_columns("recipes")}
        assert {"liked", "review"} <= {
            column["name"] for column in inspect(connection).get_columns("recipe_ratings")
        }
        recipe_columns = {column["name"] for column in inspect(connection).get_columns("recipes")}
        assert {"requested_difficulty", "request_context", "parent_recipe_id"} <= recipe_columns
        assert {"recipe_equipment"} <= set(inspect(connection).get_table_names())
    engine.dispose()


def test_normalization_downgrade_rebuilds_json_lists(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'downgrade.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = _alembic_config(database_url)
    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO users (id, email, password_salt, password_hash, created_at) VALUES (1, 'back@example.test', 's', 'h', '2026-10-12 12:00:00')")
        )
        connection.execute(text("INSERT INTO profiles (id, user_id) VALUES (1, 1)"))
        connection.execute(text("INSERT INTO profile_settings VALUES (1, 'preference', 0, 'без мяса')"))
        connection.execute(text("INSERT INTO recipes (id, user_id, mode, is_saved, description, title, preparation_time_minutes, created_at) VALUES (1, 1, 'from_products', 0, NULL, 'Омлет', NULL, '2026-10-12 12:00:00')"))
        connection.execute(text("INSERT INTO recipe_ingredients VALUES (1, 0, 'яйцо', '2 шт.')"))
        connection.execute(text("INSERT INTO recipe_steps VALUES (1, 0, 'Взбить яйца.', 2)"))
    engine.dispose()

    command.downgrade(config, "c4b92e6f78ad")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        profile = connection.execute(text("SELECT preferences, exclusions FROM profiles WHERE id = 1")).one()
        assert json.loads(profile.preferences) == ["без мяса"]
        assert json.loads(profile.exclusions) == []
        recipe = connection.execute(text("SELECT ingredients, steps, input_products FROM recipes WHERE id = 1")).one()
        assert json.loads(recipe.ingredients) == [{"name": "яйцо", "quantity": "2 шт."}]
        assert json.loads(recipe.steps) == [{"instruction": "Взбить яйца.", "duration_minutes": 2}]
        assert json.loads(recipe.input_products) == []
    engine.dispose()


def test_email_migration_preserves_accounts_and_does_not_mark_them_verified(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'email-migration.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = _alembic_config(database_url)
    command.upgrade(config, "23a4d91fb270")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,email,password_salt,password_hash,created_at) VALUES (1,'legacy@example.test','salt','hash','2026-10-12 12:00:00')"))
    engine.dispose()

    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT email,email_verified_at FROM users")).one() == ("legacy@example.test", None)
        assert "email_codes" in inspect(connection).get_table_names()
    engine.dispose()

    command.downgrade(config, "23a4d91fb270")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT email FROM users")).scalar() == "legacy@example.test"
        assert "email_codes" not in inspect(connection).get_table_names()
    engine.dispose()


def test_request_settings_migration_preserves_recipe_and_round_trips_new_table(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'request-settings.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = _alembic_config(database_url)
    command.upgrade(config, "f02b67d14e9c")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,email,password_salt,password_hash,created_at) VALUES (1,'settings@example.test','s','h','2026-10-12 12:00:00')"))
        connection.execute(text("INSERT INTO recipes (id,user_id,mode,is_saved,title,created_at) VALUES (1,1,'from_products',1,'Рис','2026-10-12 12:00:00')"))
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT title,is_saved FROM recipes")).one() == ("Рис", 1)
        assert connection.execute(text("SELECT COUNT(*) FROM recipe_request_settings")).scalar() == 0
        connection.execute(text("INSERT INTO recipe_request_settings VALUES (1,'preference',0,'без жарки')"))
        connection.execute(text("INSERT INTO recipe_request_settings VALUES (1,'exclusion',0,'молоко')"))
        assert connection.execute(text("SELECT value FROM recipe_request_settings ORDER BY kind")).scalars().all() == ["молоко", "без жарки"]
    engine.dispose()
    command.downgrade(config, "f02b67d14e9c")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "recipe_request_settings" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT title FROM recipes")).scalar() == "Рис"
    engine.dispose()


def test_nutrition_migration_can_be_reversed_without_losing_existing_recipe(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'nutrition-migration.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = _alembic_config(database_url)
    command.upgrade(config, "dc02510e2a38")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id, email, password_salt, password_hash, created_at) VALUES (1, 'nutrition@example.test', 'salt', 'hash', '2026-12-18 12:00:00')"))
        connection.execute(text("INSERT INTO recipes (id, user_id, mode, is_saved, title, created_at) VALUES (1, 1, 'from_products', 1, 'Рис', '2026-12-18 12:00:00')"))
        connection.execute(text("INSERT INTO recipe_ingredients (recipe_id, position, name, quantity) VALUES (1, 0, 'рис', '100 г')"))
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert {"recipe_nutrition_settings", "recipe_nutrition_items"} <= set(inspect(connection).get_table_names())
        assert connection.execute(text("SELECT name, quantity FROM recipe_ingredients")).one() == ("рис", "100 г")
    engine.dispose()
    command.downgrade(config, "dc02510e2a38")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "recipe_nutrition_items" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT title FROM recipes")).scalar_one() == "Рис"
    engine.dispose()


def test_library_migration_keeps_original_request_and_backfills_only_complete_snapshots(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'library-migration.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = _alembic_config(database_url)
    command.upgrade(config, "57bd19a6c042")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,email,password_salt,password_hash,created_at) VALUES (1,'library@example.test','s','h','2026-12-18 12:00:00')"))
        for recipe_id in (1, 2):
            connection.execute(text("INSERT INTO recipes (id,user_id,mode,is_saved,title,requested_difficulty,created_at) VALUES (:id,1,'from_products',1,'Рис',5,'2026-12-18 12:00:00')"), {"id": recipe_id})
            connection.execute(text("INSERT INTO recipe_ingredients VALUES (:id,0,'рис','100 г')"), {"id": recipe_id})
            connection.execute(text("INSERT INTO recipe_nutrition_settings (recipe_id,servings) VALUES (:id,2)"), {"id": recipe_id})
        connection.execute(text("INSERT INTO recipe_nutrition_items (recipe_id,position,grams,kcal,protein,fat,carbs,product_name) VALUES (1,0,100,360,7,1,79,'Рис')"))
        connection.execute(text("INSERT INTO recipe_nutrition_items (recipe_id,position,grams) VALUES (2,0,100)"))
    engine.dispose()
    command.upgrade(config, "head")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT requested_difficulty,estimated_difficulty,personal_difficulty FROM recipes WHERE id=1")).one() == (5, None, None)
        assert connection.execute(text("SELECT kcal_per_serving FROM recipe_nutrition_settings ORDER BY recipe_id")).scalars().all() == [180.0, None]
        assert connection.execute(text("SELECT COUNT(*) FROM recipe_ingredients")).scalar_one() == 2
    engine.dispose()
    command.downgrade(config, "57bd19a6c042")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "estimated_difficulty" not in {column["name"] for column in inspect(connection).get_columns("recipes")}
        assert connection.execute(text("SELECT requested_difficulty FROM recipes WHERE id=1")).scalar_one() == 5
        assert connection.execute(text("SELECT COUNT(*) FROM recipe_nutrition_items")).scalar_one() == 2
    engine.dispose()


def test_operation_metrics_migration_is_additive_and_reversible(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'operation-metrics.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = _alembic_config(database_url)
    command.upgrade(config, "8d41c2e7a903")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,email,password_salt,password_hash,created_at) VALUES (1,'metrics@example.test','s','h','2026-12-18 12:00:00')"))
    engine.dispose()
    command.upgrade(config, "3c7d52b9a146")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "operation_metrics" in inspect(connection).get_table_names()
        assert {index["name"] for index in inspect(connection).get_indexes("operation_metrics")} == {"ix_operation_metrics_occurred_id","ix_operation_metrics_user_occurred"}
        assert connection.execute(text("SELECT email FROM users")).scalar_one() == "metrics@example.test"
    engine.dispose()
    command.downgrade(config, "8d41c2e7a903")
    engine = create_engine(database_url)
    with engine.connect() as connection:
        assert "operation_metrics" not in inspect(connection).get_table_names()
        assert connection.execute(text("SELECT email FROM users")).scalar_one() == "metrics@example.test"
    engine.dispose()

def test_product_activity_migration_keeps_metrics_and_does_not_backfill(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from sqlalchemy import Table, MetaData
    database_url = f"sqlite:///{tmp_path / 'product-activity.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = _alembic_config(database_url)
    command.upgrade(config, "3c7d52b9a146")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,email,password_salt,password_hash,created_at) VALUES (1,'activity@example.test','s','h','2026-12-18 12:00:00')"))
        connection.execute(text("INSERT INTO recipes (id,user_id,mode,is_saved,title,created_at) VALUES (1,1,'from_products',1,'Рис','2026-12-18 12:00:00')"))
        metrics = Table("operation_metrics", MetaData(), autoload_with=connection)
        connection.execute(metrics.insert().values(occurred_at=datetime.now(timezone.utc), operation="generate",
            mode="from_products", provider="demo", outcome="success", duration_ms=1, recovered_request=False,
            equipment="", calls=0, attempts=0, finished_attempts=0, http_429=0, http_503=0,
            input_token_calls=0, output_token_calls=0))
    engine.dispose()
    command.upgrade(config, "head")
    engine=create_engine(database_url)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT outcome,presentation_hash,presented_at FROM operation_metrics")).one() == ("success",None,None)
        assert connection.execute(text("SELECT count(*) FROM product_activity")).scalar_one() == 0
        assert {"ix_operation_metrics_presentation_hash","ix_operation_metrics_presented_at"} <= {row["name"] for row in inspect(connection).get_indexes("operation_metrics")}
        assert connection.execute(text("SELECT title FROM recipes")).scalar_one() == "Рис"
    engine.dispose()
    command.downgrade(config,"3c7d52b9a146")
    engine=create_engine(database_url)
    with engine.connect() as connection:
        assert "product_activity" not in inspect(connection).get_table_names()
        assert "presented_at" not in {row["name"] for row in inspect(connection).get_columns("operation_metrics")}
        assert connection.execute(text("SELECT count(*) FROM operation_metrics")).scalar_one() == 1
    engine.dispose()


def test_requested_range_migration_keeps_old_text_without_inventing_boundaries(tmp_path, monkeypatch):
    database_url=f"sqlite:///{tmp_path / 'requested-range.db'}"
    monkeypatch.setenv("DATABASE_URL",database_url)
    config=_alembic_config(database_url)
    command.upgrade(config,"a61f04c37de2")
    engine=create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,email,password_salt,password_hash,created_at) VALUES (1,'range@example.test','s','h','2026-12-18 12:00:00')"))
        connection.execute(text("INSERT INTO recipes (id,user_id,mode,is_saved,title,request_context,created_at) VALUES (1,1,'from_products',0,'Рис','Сложность приготовления: от легко до сложно.','2026-12-18 12:00:00')"))
    engine.dispose()
    command.upgrade(config,"head")
    engine=create_engine(database_url)
    with engine.begin() as connection:
        assert connection.execute(text("SELECT requested_difficulty_min,requested_difficulty_max,request_context FROM recipes")).one()==(None,None,"Сложность приготовления: от легко до сложно.")
        connection.execute(text("UPDATE recipes SET requested_difficulty_min=1,requested_difficulty_max=3"))
        assert connection.execute(text("SELECT requested_difficulty_min,requested_difficulty_max FROM recipes")).one()==(1,3)
    engine.dispose()
    command.downgrade(config,"a61f04c37de2")
    engine=create_engine(database_url)
    with engine.connect() as connection:
        assert "requested_difficulty_min" not in {row["name"] for row in inspect(connection).get_columns("recipes")}
        assert connection.execute(text("SELECT title,request_context FROM recipes")).one()==("Рис","Сложность приготовления: от легко до сложно.")
    engine.dispose()
