"""Сохраняет разовые условия подбора для повторного открытия и доработки."""
from alembic import op
import sqlalchemy as sa


revision = "ce281a06bd43"
down_revision = "f02b67d14e9c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "recipe_request_settings",
        sa.Column("recipe_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("value", sa.String(100), nullable=False),
        sa.CheckConstraint("kind IN ('preference', 'exclusion')", name="ck_recipe_request_setting_kind"),
        sa.ForeignKeyConstraint(["recipe_id"], ["recipes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("recipe_id", "kind", "position"),
    )


def downgrade() -> None:
    op.drop_table("recipe_request_settings")
