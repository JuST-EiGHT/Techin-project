"""Потолок хранения в расчёте цены (решение владельца 17.12.2026)

Хранение на одну продажу — не больше хранения товара за N дней (настройка магазина, пусто — 30): товар, который
продаётся реже, не тянет на цену месяцы хранения.

Revision ID: 20261217_storage_cap_days
Revises: 20261210_ladder_step_days
Create Date: 2026-12-17
"""

import sqlalchemy as sa

from alembic import op

revision = "20261217_storage_cap_days"
down_revision = "20261210_ladder_step_days"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_settings", sa.Column("price_storage_cap_days", sa.Integer()))


def downgrade() -> None:
    op.drop_column("user_settings", "price_storage_cap_days")
