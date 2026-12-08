"""Реферальная программа (шаг 11.10): тексты сообщений участнику, канал по умолчанию, напоминания

Revision ID: 20261207_referral_messages
Revises: 20261202_promo_terms
Create Date: 2026-12-07
"""

import sqlalchemy as sa

from alembic import op

revision = "20261207_referral_messages"
down_revision = "20261202_promo_terms"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("referral_programs", sa.Column("invite_text", sa.Text()))
    op.add_column("referral_programs", sa.Column("reward_text", sa.Text()))
    op.add_column("referral_programs", sa.Column("default_channel", sa.String(16)))
    op.add_column("referral_programs", sa.Column("report_days", sa.Integer()))
    op.add_column("referral_programs", sa.Column("codes_min", sa.Integer()))


def downgrade() -> None:
    for name in ("codes_min", "report_days", "default_channel", "reward_text", "invite_text"):
        op.drop_column("referral_programs", name)
