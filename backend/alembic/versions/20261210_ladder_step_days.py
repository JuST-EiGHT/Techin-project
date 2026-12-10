"""Лесенка акций: свой срок у ступени (правка владельца 10.12.2026)

Владелец задаёт у ступени, сколько дней она держится (больше или меньше «Настроек лесенки»), в пределах дат акции
Ozon. Пусто — действует настройка. Ступени плана хранятся версиями, поэтому новая колонка — у строк ступеней.

Revision ID: 20261210_ladder_step_days
Revises: 20261209_merge_customer_ladder
Create Date: 2026-12-10
"""

import sqlalchemy as sa

from alembic import op

revision = "20261210_ladder_step_days"
down_revision = "20261209_merge_customer_ladder"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("promo_ladder_steps", sa.Column("owner_days", sa.Integer()))


def downgrade() -> None:
    op.drop_column("promo_ladder_steps", "owner_days")
