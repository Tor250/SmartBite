"""Обратимая миграция меню сохраняет прежние аккаунты и форму схемы."""

from alembic import command
from sqlalchemy import create_engine, inspect, text

from test_migrations import _alembic_config


def test_new_tables_upgrade_downgrade_and_existing_account(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'week-plans.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = _alembic_config(url)
    command.upgrade(config, "a79d02c6e418")
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO users (id,email,password_salt,password_hash,created_at) VALUES (1,'week@example.test','salt','hash','2027-01-02')"))
    command.upgrade(config, "head")
    with engine.begin() as connection:
        assert {"week_plans", "week_plan_entries"} <= set(inspect(connection).get_table_names())
        assert connection.scalar(text("SELECT email FROM users WHERE id=1")) == "week@example.test"
        connection.execute(text("INSERT INTO week_plans (id,user_id,week,version) VALUES (1,1,'2027-01-04',1)"))
        connection.execute(text("INSERT INTO week_plan_entries (plan_id,slot,recipe_id,batches,done) VALUES (1,0,NULL,1,0)"))
        fks = inspect(connection).get_foreign_keys("week_plan_entries")
        assert any(row["referred_table"] == "recipes" and row["options"]["ondelete"] == "SET NULL" for row in fks)
    command.check(config)
    command.downgrade(config, "a79d02c6e418")
    with engine.connect() as connection:
        assert "week_plans" not in inspect(connection).get_table_names()
        assert connection.scalar(text("SELECT email FROM users WHERE id=1")) == "week@example.test"
    command.upgrade(config, "head")
    command.check(config)
    engine.dispose()
