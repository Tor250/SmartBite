"""Добавляет отдельное назначение одноразового кода входа."""
from alembic import op

revision = "ab41d1b795c2"
down_revision = "91dc2b790fa6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("email_codes") as batch:
        batch.drop_constraint("ck_email_code_purpose", type_="check")
        batch.create_check_constraint("ck_email_code_purpose", "purpose IN ('email_verification', 'password_reset', 'login')")


def downgrade() -> None:
    op.execute("DELETE FROM email_codes WHERE purpose = 'login'")
    with op.batch_alter_table("email_codes") as batch:
        batch.drop_constraint("ck_email_code_purpose", type_="check")
        batch.create_check_constraint("ck_email_code_purpose", "purpose IN ('email_verification', 'password_reset')")
