"""Явные метки личной библиотеки."""
from alembic import op
import sqlalchemy as sa


revision = "e8c929f41b60"
down_revision = "a79d02c6e418"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "recipe_tags",
        sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("recipes.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("tag", sa.String(32), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
    )


def downgrade():
    op.drop_table("recipe_tags")
