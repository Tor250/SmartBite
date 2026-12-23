"""БЖУ на порцию из сохранённых снимков, без сети и нового каталога."""
import math

from alembic import op
import sqlalchemy as sa

revision = "a79d02c6e418"
down_revision = "f64a08c2d913"
branch_labels = None
depends_on = None

MACROS = ("protein", "fat", "carbs")
COMPLETE = (
    "(protein_per_serving IS NULL AND fat_per_serving IS NULL AND carbs_per_serving IS NULL) OR "
    "(kcal_per_serving IS NOT NULL AND protein_per_serving IS NOT NULL AND "
    "fat_per_serving IS NOT NULL AND carbs_per_serving IS NOT NULL)"
)


def _per_serving(servings, saved_kcal, rows):
    """Повторяем арифметику сохранения только для полностью известных снимков."""
    if type(servings) is not int or not 1 <= servings <= 20 or not 1 <= len(rows) <= 40:
        return None
    keys = ("kcal", *MACROS)
    totals = dict.fromkeys(keys, 0.0)
    for row in rows:
        grams = row["grams"]
        if not row["product_name"] or not row["food_id"] or type(grams) not in (int, float):
            return None
        if not math.isfinite(grams) or not 0 < grams <= 10000:
            return None
        for key in keys:
            value = row[key]
            limit = 1000 if key == "kcal" else 100
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= limit:
                return None
            totals[key] += round(value * grams / 100, 2)
    result = {key: round(round(value, 1) / servings, 1) for key, value in totals.items()}
    # Несогласованный прежний кеш не исправляем предположением.
    if saved_kcal != result["kcal"]:
        return None
    return {key + "_per_serving": result[key] for key in MACROS}


def upgrade():
    with op.batch_alter_table("recipe_nutrition_settings") as table:
        for key in MACROS:
            table.add_column(sa.Column(key + "_per_serving", sa.Float(), nullable=True))
            table.create_check_constraint("ck_nutrition_" + key, key + "_per_serving BETWEEN 0 AND 400000")
        table.create_check_constraint("ck_nutrition_macros_complete", COMPLETE)

    connection = op.get_bind()
    settings = sa.table("recipe_nutrition_settings", sa.column("recipe_id"), sa.column("servings"),
                        sa.column("kcal_per_serving"), *(sa.column(key + "_per_serving") for key in MACROS))
    ingredients = sa.table("recipe_ingredients", sa.column("recipe_id"), sa.column("position"))
    snapshots = sa.table("recipe_nutrition_items", sa.column("recipe_id"), sa.column("position"),
                         *(sa.column(key) for key in ("grams", "food_id", "product_name", "kcal", *MACROS)))
    last_id = 0
    while True:
        batch = connection.execute(sa.select(settings.c.recipe_id, settings.c.servings, settings.c.kcal_per_serving)
            .where(settings.c.recipe_id > last_id, settings.c.kcal_per_serving.is_not(None))
            .order_by(settings.c.recipe_id).limit(200)).mappings().all()
        if not batch:
            break
        ids = [row["recipe_id"] for row in batch]
        rows = connection.execute(sa.select(ingredients.c.recipe_id, ingredients.c.position,
            *(snapshots.c[key] for key in ("grams", "food_id", "product_name", "kcal", *MACROS)))
            .select_from(ingredients.outerjoin(snapshots, sa.and_(
                ingredients.c.recipe_id == snapshots.c.recipe_id, ingredients.c.position == snapshots.c.position)))
            .where(ingredients.c.recipe_id.in_(ids))
            .order_by(ingredients.c.recipe_id, ingredients.c.position)).mappings()
        by_recipe = {identity: [] for identity in ids}
        for row in rows:
            by_recipe[row["recipe_id"]].append(row)
        for row in batch:
            result = _per_serving(row["servings"], row["kcal_per_serving"], by_recipe[row["recipe_id"]])
            if result is not None:
                connection.execute(settings.update().where(settings.c.recipe_id == row["recipe_id"]).values(**result))
        last_id = ids[-1]


def downgrade():
    with op.batch_alter_table("recipe_nutrition_settings") as table:
        table.drop_constraint("ck_nutrition_macros_complete", type_="check")
        for key in reversed(MACROS):
            table.drop_constraint("ck_nutrition_" + key, type_="check")
            table.drop_column(key + "_per_serving")
