"""Подтверждение почты и одноразовые коды."""
from alembic import op
import sqlalchemy as sa


revision = "f02b67d14e9c"
down_revision = "23a4d91fb270"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "email_codes",
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("purpose", sa.String(30), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivery_status", sa.String(12), nullable=False),
        sa.Column("failed_attempts", sa.Integer(), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("issue_id", sa.String(32), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.CheckConstraint("purpose IN ('email_verification', 'password_reset')", name="ck_email_code_purpose"),
        sa.CheckConstraint("delivery_status IN ('pending', 'accepted', 'failed')", name="ck_email_code_delivery"),
        sa.CheckConstraint("failed_attempts >= 0 AND revision >= 0", name="ck_email_code_counters"),
        sa.ForeignKeyConstraint(["email"], ["users.email"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("email", "purpose"),
    )


def downgrade() -> None:
    op.drop_table("email_codes")
    op.drop_column("users", "email_verified_at")
