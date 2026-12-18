"""Добавляет настройки данных, контекст здоровья и оценки рецепта."""
from alembic import op
import sqlalchemy as sa

revision = "91dc2b790fa6"
down_revision = "ce281a06bd43"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name in ("use_preferences", "learn_from_feedback", "collect_statistics", "save_history"):
        op.add_column("profiles", sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.true()))
    for name in ("ai_review_enabled", "share_health_context"):
        op.add_column("profiles", sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table("profile_settings") as batch:
        batch.drop_constraint("ck_profile_setting_kind", type_="check")
        batch.create_check_constraint("ck_profile_setting_kind", "kind IN ('preference', 'exclusion', 'allergy', 'condition', 'medication')")
    op.add_column("recipes", sa.Column("review_status", sa.String(20), nullable=False, server_default="not_requested"))
    op.add_column("recipe_ratings", sa.Column("taste_score", sa.Integer(), nullable=True))
    op.add_column("recipe_ratings", sa.Column("clarity_score", sa.Integer(), nullable=True))
    op.create_index("ix_recipes_user_created_id", "recipes", ["user_id", "created_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_recipes_user_created_id", table_name="recipes")
    op.drop_column("recipe_ratings", "clarity_score")
    op.drop_column("recipe_ratings", "taste_score")
    op.drop_column("recipes", "review_status")
    op.execute("DELETE FROM profile_settings WHERE kind IN ('allergy', 'condition', 'medication')")
    with op.batch_alter_table("profile_settings") as batch:
        batch.drop_constraint("ck_profile_setting_kind", type_="check")
        batch.create_check_constraint("ck_profile_setting_kind", "kind IN ('preference', 'exclusion')")
    for name in ("share_health_context", "ai_review_enabled", "save_history", "collect_statistics", "learn_from_feedback", "use_preferences"):
        op.drop_column("profiles", name)
