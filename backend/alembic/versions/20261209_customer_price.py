"""Цена для покупателя (шаг 4.3b): снимки /v1/product/prices/details — новая строка только при изменении

Revision ID: 20261209_customer_price
Revises: 20261207_referral_messages
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "20261209_customer_price"
down_revision = "20261207_referral_messages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "customer_prices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("product_id", sa.Uuid(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("snapshot_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("customer_price", sa.Numeric(12, 2)),
        sa.Column("currency", sa.String(8)),
        sa.Column("price_limit", sa.Numeric(12, 2)),
        sa.Column("raw", sa.JSON().with_variant(postgresql.JSONB(), "postgresql")),
    )
    op.create_index("ix_customer_prices_product_snapshot", "customer_prices", ["product_id", "snapshot_at"])


def downgrade() -> None:
    op.drop_index("ix_customer_prices_product_snapshot", table_name="customer_prices")
    op.drop_table("customer_prices")
