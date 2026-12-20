"""Явные обращения пользователя с необязательным приложением вводных."""
from alembic import op
import sqlalchemy as sa

revision = "e37a95f0b241"
down_revision = "d26f84e9a130"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("feedback_reports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("comment", sa.String(2000), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=True),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("client_occurred_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("input_json", sa.String(16384), nullable=True),
        sa.CheckConstraint("kind IN ('feedback', 'problem')", name="ck_feedback_kind"),
        sa.CheckConstraint("length(comment) BETWEEN 1 AND 2000", name="ck_feedback_comment_size"),
        sa.CheckConstraint("http_status IS NULL OR http_status BETWEEN 100 AND 599", name="ck_feedback_http"),
        sa.CheckConstraint("input_json IS NULL OR length(input_json) <= 16384", name="ck_feedback_input_size"))
    op.create_index("ix_feedback_reports_created_id", "feedback_reports", ["created_at", "id"])
    op.create_index("ix_feedback_reports_user_created", "feedback_reports", ["user_id", "created_at"])
    op.create_index("ix_feedback_reports_request_id", "feedback_reports", ["request_id"])


def downgrade():
    op.drop_index("ix_feedback_reports_request_id", table_name="feedback_reports")
    op.drop_index("ix_feedback_reports_user_created", table_name="feedback_reports")
    op.drop_index("ix_feedback_reports_created_id", table_name="feedback_reports")
    op.drop_table("feedback_reports")
