"""Статус обработки обращения без изменения содержимого и срока хранения."""
from alembic import op
import sqlalchemy as sa

revision = "f64a08c2d913"
down_revision = "e37a95f0b241"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("feedback_reports") as table:
        table.add_column(sa.Column("processing_status", sa.String(16), nullable=False, server_default="new"))
        table.add_column(sa.Column("processing_updated_at", sa.DateTime(timezone=True), nullable=True))
        table.create_check_constraint("ck_feedback_processing_status",
                                      "processing_status IN ('new', 'in_progress', 'closed')")


def downgrade():
    with op.batch_alter_table("feedback_reports") as table:
        table.drop_constraint("ck_feedback_processing_status", type_="check")
        table.drop_column("processing_updated_at")
        table.drop_column("processing_status")
