"""Условия акций (шаг 9.2a): заблокированные товары, промокод, целевая аудитория, сумма заказа; бустинг товара

Revision ID: 20261202_promo_terms
Revises: 20261201_promo_ladders
Create Date: 2026-12-02
"""

import sqlalchemy as sa

from alembic import op

revision = "20261202_promo_terms"
down_revision = "20261201_promo_ladders"
branch_labels = None
depends_on = None

PRODUCT_COLUMNS = (
    ("current_boost", sa.Numeric(6, 2)), ("min_boost", sa.Numeric(6, 2)), ("max_boost", sa.Numeric(6, 2)),
    ("price_min_elastic", sa.Numeric(12, 2)), ("price_max_elastic", sa.Numeric(12, 2)),
)


def upgrade() -> None:
    op.add_column("promotions", sa.Column("banned_products_count", sa.Integer()))
    op.add_column("promotions", sa.Column("is_voucher_action", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("promotions", sa.Column("with_targeting", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("promotions", sa.Column("order_amount", sa.Numeric(12, 2)))
    for name, type_ in PRODUCT_COLUMNS:
        op.add_column("promotion_products", sa.Column(name, type_))


def downgrade() -> None:
    for name, _ in reversed(PRODUCT_COLUMNS):
        op.drop_column("promotion_products", name)
    for name in ("order_amount", "with_targeting", "is_voucher_action", "banned_products_count"):
        op.drop_column("promotions", name)
