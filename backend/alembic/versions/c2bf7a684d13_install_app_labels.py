"""Private application labels, alternate names and staff notes."""
import sqlalchemy as sa
from alembic import op

revision = "c2bf7a684d13"
down_revision = "bad7e0942f61"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("install_apps", sa.Column("in_history", sa.Boolean(), nullable=True))
    op.add_column("install_apps", sa.Column("history_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("install_apps", sa.Column("staff_label", sa.String(120), nullable=True))
    op.add_column("install_apps", sa.Column("search_aliases", sa.String(500), nullable=True))
    op.add_column("install_apps", sa.Column("staff_note", sa.String(800), nullable=True))


def downgrade() -> None:
    op.drop_column("install_apps", "history_checked_at")
    op.drop_column("install_apps", "in_history")
    op.drop_column("install_apps", "staff_note")
    op.drop_column("install_apps", "search_aliases")
    op.drop_column("install_apps", "staff_label")
