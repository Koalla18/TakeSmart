"""Separate staff requests for store visits from checkout orders."""
import sqlalchemy as sa
from alembic import op

revision = "f386bd72c9e1"
down_revision = "7d4b9f20a3c1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "store_visits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("model", sa.String(600), nullable=False),
        sa.Column("price", sa.Numeric(12, 2), nullable=False),
        sa.Column("trade_in_model", sa.String(600)),
        sa.Column("visitor", sa.String(120)),
        sa.Column("phone", sa.String(15), nullable=False),
        sa.Column("visit_date", sa.Date()),
        sa.Column("visit_time", sa.Time()),
        sa.Column("note", sa.String(2000)),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_store_visits_schedule", "store_visits", ["completed_at", "visit_date", "visit_time"])


def downgrade() -> None:
    op.drop_table("store_visits")
