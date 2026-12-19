"""Ключи повторяемого сохранения и tombstone удалённых копий."""
from alembic import op
import sqlalchemy as sa

revision = "c91e24f63a80"
down_revision = "b72e913a6d05"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("recipe_import_operations",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("key_hash", sa.String(64), primary_key=True),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("recipes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_recipe_import_operations_recipe_id", "recipe_import_operations", ["recipe_id"])


def downgrade():
    op.drop_index("ix_recipe_import_operations_recipe_id", table_name="recipe_import_operations")
    op.drop_table("recipe_import_operations")
