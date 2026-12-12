"""Keep the trade-in estimate agreed with the visitor."""
import sqlalchemy as sa
from alembic import op

revision = "bad7e0942f61"
down_revision = "f386bd72c9e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("store_visits", sa.Column("trade_in_estimate", sa.Numeric(12, 2), nullable=True))


def downgrade() -> None:
    op.drop_column("store_visits", "trade_in_estimate")
