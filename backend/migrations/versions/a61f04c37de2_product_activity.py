"""Показ рецепта и новые события сохранения/оценки/ссылки."""
from alembic import op
import sqlalchemy as sa

revision = "a61f04c37de2"
down_revision = "3c7d52b9a146"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("operation_metrics", sa.Column("presentation_hash", sa.String(64), nullable=True))
    op.add_column("operation_metrics", sa.Column("presented_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_operation_metrics_presentation_hash", "operation_metrics", ["presentation_hash"], unique=True)
    op.create_index("ix_operation_metrics_presented_at", "operation_metrics", ["presented_at"])
    op.create_table("product_activity",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("recipe_id", sa.Integer(), sa.ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_type", sa.String(20), nullable=False),
        sa.Column("liked", sa.Boolean(), nullable=True),
        sa.Column("suitable", sa.Boolean(), nullable=True),
        sa.Column("taste_score", sa.Integer(), nullable=True),
        sa.Column("clarity_score", sa.Integer(), nullable=True),
        sa.CheckConstraint("event_type IN ('saved', 'rated', 'share_created')", name="ck_activity_type"),
        sa.CheckConstraint("taste_score IS NULL OR (taste_score >= 1 AND taste_score <= 5)", name="ck_activity_taste"),
        sa.CheckConstraint("clarity_score IS NULL OR (clarity_score >= 1 AND clarity_score <= 5)", name="ck_activity_clarity"))
    op.create_index("ix_product_activity_occurred_id", "product_activity", ["occurred_at", "id"])
    op.create_index("ix_product_activity_user_occurred", "product_activity", ["user_id", "occurred_at"])


def downgrade():
    op.drop_table("product_activity")
    op.drop_index("ix_operation_metrics_presented_at", table_name="operation_metrics")
    op.drop_index("ix_operation_metrics_presentation_hash", table_name="operation_metrics")
    op.drop_column("operation_metrics", "presented_at")
    op.drop_column("operation_metrics", "presentation_hash")
