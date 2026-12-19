"""Сохраняет уточнения КБЖУ и снимки источников для рецепта владельца."""
from alembic import op
import sqlalchemy as sa

revision = "57bd19a6c042"
down_revision = "dc02510e2a38"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "recipe_nutrition_settings",
        sa.Column("recipe_id", sa.Integer(), nullable=False),
        sa.Column("servings", sa.Integer(), nullable=False),
        sa.CheckConstraint("servings >= 1 AND servings <= 20", name="ck_nutrition_servings"),
        sa.ForeignKeyConstraint(["recipe_id"], ["recipes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("recipe_id"),
    )
    op.create_table(
        "recipe_nutrition_items",
        sa.Column("recipe_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("food_id", sa.String(40), nullable=True),
        sa.Column("grams", sa.Float(), nullable=True),
        sa.Column("product_name", sa.String(200), nullable=True),
        sa.Column("kcal", sa.Float(), nullable=True),
        sa.Column("protein", sa.Float(), nullable=True),
        sa.Column("fat", sa.Float(), nullable=True),
        sa.Column("carbs", sa.Float(), nullable=True),
        sa.Column("source", sa.String(200), nullable=True),
        sa.Column("source_url", sa.String(500), nullable=True),
        sa.Column("kind", sa.String(20), nullable=True),
        sa.CheckConstraint("position >= 0", name="ck_nutrition_position"),
        sa.CheckConstraint("grams IS NULL OR (grams > 0 AND grams <= 10000)", name="ck_nutrition_grams"),
        sa.ForeignKeyConstraint(["recipe_id"], ["recipe_nutrition_settings.recipe_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["recipe_id", "position"], ["recipe_ingredients.recipe_id", "recipe_ingredients.position"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("recipe_id", "position"),
    )


def downgrade():
    op.drop_table("recipe_nutrition_items")
    op.drop_table("recipe_nutrition_settings")
