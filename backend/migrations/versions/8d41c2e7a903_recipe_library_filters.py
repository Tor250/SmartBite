"""Оценка сложности и полный сохранённый расчёт калорий на порцию."""
from alembic import op
import sqlalchemy as sa

revision = "8d41c2e7a903"
down_revision = "57bd19a6c042"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("recipes") as batch:
        batch.add_column(sa.Column("estimated_difficulty", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("personal_difficulty", sa.Integer(), nullable=True))
        batch.create_check_constraint("ck_recipe_estimated_difficulty", "estimated_difficulty BETWEEN 1 AND 5")
        batch.create_check_constraint("ck_recipe_personal_difficulty", "personal_difficulty BETWEEN 1 AND 5")
    with op.batch_alter_table("recipe_nutrition_settings") as batch:
        batch.add_column(sa.Column("kcal_per_serving", sa.Float(), nullable=True))
        batch.create_check_constraint("ck_nutrition_kcal", "kcal_per_serving >= 0")
    # Старые расчёты восстанавливаются только из их снимков, без сети и нового подбора продуктов.
    connection = op.get_bind()
    settings = connection.execute(sa.text("SELECT recipe_id, servings FROM recipe_nutrition_settings")).all()
    for recipe_id, servings in settings:
        rows = connection.execute(sa.text(
            "SELECT grams, kcal, protein, fat, carbs, product_name FROM recipe_nutrition_items WHERE recipe_id=:id"
        ), {"id": recipe_id}).all()
        ingredients = connection.execute(sa.text(
            "SELECT COUNT(*) FROM recipe_ingredients WHERE recipe_id=:id"
        ), {"id": recipe_id}).scalar_one()
        if not rows or len(rows) != ingredients or any(
            row.grams is None or not row.product_name or any(value is None for value in (row.kcal, row.protein, row.fat, row.carbs))
            for row in rows
        ):
            continue
        total = round(sum(round(row.kcal * row.grams / 100, 2) for row in rows), 1)
        connection.execute(sa.text(
            "UPDATE recipe_nutrition_settings SET kcal_per_serving=:kcal WHERE recipe_id=:id"
        ), {"id": recipe_id, "kcal": round(total / servings, 1)})


def downgrade():
    with op.batch_alter_table("recipe_nutrition_settings") as batch:
        batch.drop_constraint("ck_nutrition_kcal", type_="check")
        batch.drop_column("kcal_per_serving")
    with op.batch_alter_table("recipes") as batch:
        batch.drop_constraint("ck_recipe_estimated_difficulty", type_="check")
        batch.drop_constraint("ck_recipe_personal_difficulty", type_="check")
        batch.drop_column("personal_difficulty")
        batch.drop_column("estimated_difficulty")
