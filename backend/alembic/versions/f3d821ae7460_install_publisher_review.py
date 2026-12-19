"""Private release checks for the application desk."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "f3d821ae7460"
down_revision = "c2bf7a684d13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("install_apps", sa.Column("review_record", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("install_apps", "review_record")
