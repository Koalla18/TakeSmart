"""Allow full color labels on products and their images."""

import sqlalchemy as sa
from alembic import op

revision = "251a7d6c43ba"
down_revision = "bc82fb634dc1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("products", "color", existing_type=sa.String(50), type_=sa.String(255))
    op.alter_column("product_images", "variant_color", existing_type=sa.String(80), type_=sa.String(255))


def downgrade() -> None:
    op.alter_column("product_images", "variant_color", existing_type=sa.String(255), type_=sa.String(80))
    op.alter_column("products", "color", existing_type=sa.String(255), type_=sa.String(50))
