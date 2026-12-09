"""Лесенка акций по времени (правка 09.12.2026): шаг ступени от и до, сколько дней держится ступень

Ступени входят по очереди: следующая — не раньше, чем предыдущая продержится ladder_hold_days (по умолчанию 3).
Шаг между ступенями — от ladder_step_pct (теперь по умолчанию 1 %) до ladder_step_max_pct (3 %). Сохранённый шаг 3 %
был прежним значением по умолчанию (форма настроек сохраняет все поля) — он сбрасывается, чтобы действовал новый.

Revision ID: 20261209_ladder_queue
Revises: 20261207_referral_messages
Create Date: 2026-12-09
"""

import sqlalchemy as sa

from alembic import op

revision = "20261209_ladder_queue"
down_revision = "20261207_referral_messages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_settings", sa.Column("ladder_step_max_pct", sa.Numeric(5, 2)))
    op.add_column("user_settings", sa.Column("ladder_hold_days", sa.Integer()))
    op.execute("UPDATE user_settings SET ladder_step_pct = NULL WHERE ladder_step_pct = 3")


def downgrade() -> None:
    op.drop_column("user_settings", "ladder_hold_days")
    op.drop_column("user_settings", "ladder_step_max_pct")
