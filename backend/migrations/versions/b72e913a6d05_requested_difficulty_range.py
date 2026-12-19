"""Явный диапазон пожелания сложности, без разбора прошлых комментариев."""
from alembic import op
import sqlalchemy as sa

revision = "b72e913a6d05"
down_revision = "a61f04c37de2"
branch_labels = None
depends_on = None


def upgrade():
    for table, names in (("recipes", ("requested_difficulty_min", "requested_difficulty_max")),
                         ("operation_metrics", ("difficulty_min", "difficulty_max"))):
        for name in names:
            op.add_column(table, sa.Column(name, sa.Integer(), nullable=True))


def downgrade():
    for table, names in (("operation_metrics", ("difficulty_min", "difficulty_max")),
                         ("recipes", ("requested_difficulty_min", "requested_difficulty_max"))):
        for name in reversed(names):
            op.drop_column(table, name)
