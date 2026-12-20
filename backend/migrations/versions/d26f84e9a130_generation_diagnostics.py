"""Закрытая диагностика исходного запроса с коротким хранением."""
from alembic import op
import sqlalchemy as sa

revision = "d26f84e9a130"
down_revision = "c91e24f63a80"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("generation_diagnostics",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=True),
        sa.Column("operation", sa.String(20), nullable=False),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("provider", sa.String(12), nullable=False),
        sa.Column("outcome", sa.String(24), nullable=False),
        sa.Column("stage", sa.String(24), nullable=False),
        sa.Column("reason_code", sa.String(40), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("provider_http_status", sa.Integer(), nullable=True),
        sa.Column("app_version", sa.String(80), nullable=True),
        sa.Column("input_json", sa.String(16384), nullable=False),
        sa.CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="ck_diagnostic_duration"),
        sa.CheckConstraint("provider_http_status IS NULL OR provider_http_status BETWEEN 100 AND 599", name="ck_diagnostic_http"),
        sa.CheckConstraint("length(input_json) <= 16384", name="ck_diagnostic_input_size"))
    op.create_index("ix_generation_diagnostics_occurred_id", "generation_diagnostics", ["occurred_at", "id"])
    op.create_index("ix_generation_diagnostics_user_occurred", "generation_diagnostics", ["user_id", "occurred_at"])
    op.create_index("ix_generation_diagnostics_request_id", "generation_diagnostics", ["request_id"])


def downgrade():
    op.drop_index("ix_generation_diagnostics_request_id", table_name="generation_diagnostics")
    op.drop_index("ix_generation_diagnostics_user_occurred", table_name="generation_diagnostics")
    op.drop_index("ix_generation_diagnostics_occurred_id", table_name="generation_diagnostics")
    op.drop_table("generation_diagnostics")
