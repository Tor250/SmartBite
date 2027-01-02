"""Недельное меню аккаунта, без копий состава и исходных запросов."""

from alembic import op
import sqlalchemy as sa

revision = "71e39b2f6d08"
down_revision = "a79d02c6e418"


def upgrade():
    op.create_table("week_plans",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("week", sa.Date(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.UniqueConstraint("user_id", "week", name="uq_week_plan_owner_week"),
        sa.CheckConstraint("version BETWEEN 1 AND 2147483647", name="ck_week_plan_version"))
    op.create_table("week_plan_entries",
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("week_plans.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("slot", sa.Integer(), primary_key=True),
        sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("recipes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("batches", sa.Integer(), nullable=False),
        sa.Column("done", sa.Boolean(), nullable=False),
        sa.CheckConstraint("slot BETWEEN 0 AND 20", name="ck_week_entry_slot"),
        sa.CheckConstraint("batches BETWEEN 1 AND 10", name="ck_week_entry_batches"))
    op.create_index("ix_week_plan_entries_recipe_id", "week_plan_entries", ["recipe_id"])


def downgrade():
    op.drop_index("ix_week_plan_entries_recipe_id", table_name="week_plan_entries")
    op.drop_table("week_plan_entries")
    op.drop_table("week_plans")
