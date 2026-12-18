"""Сохраняет выбор поставщика в профиле и запросе рецепта."""
from alembic import op
import sqlalchemy as sa
revision = "dc02510e2a38"
down_revision = "ab41d1b795c2"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("profiles", sa.Column("provider", sa.String(20), nullable=False, server_default="default"))
    op.add_column("recipes", sa.Column("provider", sa.String(20), nullable=False, server_default="default"))


def downgrade():
    op.drop_column("recipes", "provider")
    op.drop_column("profiles", "provider")
