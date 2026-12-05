"""Reindex prices for newly recognized devices while preserving active variants."""

import logging

from alembic import context, op
import sqlalchemy as sa

revision = "7d4b9f20a3c1"
down_revision = "251a7d6c43ba"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)


def upgrade() -> None:
    if context.is_offline_mode():
        return
    from src.app.core.avito_catalog import prepare, price_hash, publish
    from src.app.database.models.avito_catalog import imports, variants
    from src.app.database.models.site_setting import SiteSetting

    connection = op.get_bind()
    config = connection.scalar(sa.select(SiteSetting.value).where(SiteSetting.key == "avito_bot_config").with_for_update())
    price = config.get("price_list") if isinstance(config, dict) else None
    if not isinstance(price, str) or not price.strip():
        return

    current = connection.execute(
        sa.select(imports.c.id, imports.c.source).where(imports.c.source_hash == price_hash(price))
        .order_by(imports.c.id.desc()).limit(1)
    ).one_or_none()
    prepared, _ = prepare(price)
    if not prepared:
        return
    if current is not None:
        old = {row.key: (row.price, row.available) for row in connection.execute(
            sa.select(variants.c.key, variants.c.price, variants.c.available).where(variants.c.import_id == current.id)
        )}
        new = {row["key"]: (row["price"], row["available"]) for row in prepared}
        if any(new.get(key) != value for key, value in old.items()):
            logger.warning("Avito catalog refresh skipped because existing price rows would change")
            return
        if len(old) == len(new):
            return
    publish(connection, price, source=current.source if current else None)


def downgrade() -> None:
    # The existing and refreshed revisions are both valid snapshots of the same source.
    pass
