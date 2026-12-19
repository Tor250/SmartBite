"""Технические метрики операций без запросов, рецептов и секретов."""
from alembic import op
import sqlalchemy as sa

revision = "3c7d52b9a146"
down_revision = "8d41c2e7a903"
branch_labels = None
depends_on = None


def upgrade():
    columns = [
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("operation", sa.String(20), nullable=False),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("provider", sa.String(12), nullable=False),
        sa.Column("outcome", sa.String(24), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("recovered_request", sa.Boolean(), nullable=False),
        sa.Column("difficulty", sa.Integer(), nullable=True),
        sa.Column("equipment", sa.String(100), nullable=False),
    ]
    for name in ("calls", "attempts", "finished_attempts", "http_429", "http_503", "input_token_calls", "output_token_calls"):
        columns.append(sa.Column(name, sa.Integer(), nullable=False))
    for name in ("input_tokens", "output_tokens", "thought_tokens", "total_tokens"):
        columns.append(sa.Column(name, sa.Integer(), nullable=True))
    op.create_table("operation_metrics", *columns,
        sa.CheckConstraint("calls >= 0 AND attempts >= 0 AND finished_attempts >= 0", name="ck_metric_calls"),
        sa.CheckConstraint("http_429 >= 0 AND http_503 >= 0 AND duration_ms >= 0", name="ck_metric_counters"))
    op.create_index("ix_operation_metrics_occurred_id", "operation_metrics", ["occurred_at", "id"])
    op.create_index("ix_operation_metrics_user_occurred", "operation_metrics", ["user_id", "occurred_at"])


def downgrade():
    op.drop_table("operation_metrics")
