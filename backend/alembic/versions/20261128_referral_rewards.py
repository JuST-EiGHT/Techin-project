"""Реферальная программа (шаг 11.9): правило награды, акции «Скидка по промокоду», промокоды, выданные награды

Revision ID: 20261128_referral_rewards
Revises: 20261128_traffic_reports
Create Date: 2026-11-28
"""

import sqlalchemy as sa

from alembic import op

revision = "20261128_referral_rewards"
down_revision = "20261128_traffic_reports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("referral_programs", sa.Column("reward_every", sa.Integer()))
    op.add_column("referral_programs", sa.Column("reward_type", sa.String(8)))
    op.add_column("referral_programs", sa.Column("reward_value", sa.Numeric(12, 2)))
    op.add_column("referral_events", sa.Column("reward_id", sa.Uuid()))
    op.create_table(
        "referral_actions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("preview_id", sa.Uuid()),
        sa.Column("ozon_action_id", sa.BigInteger()),
        sa.Column("title", sa.String(256), nullable=False),
        sa.Column("discount_type", sa.String(8), nullable=False),
        sa.Column("discount_value", sa.Numeric(12, 2), nullable=False),
        sa.Column("date_start", sa.Date(), nullable=False),
        sa.Column("date_end", sa.Date(), nullable=False),
        sa.Column("count_codes", sa.Integer(), nullable=False),
        sa.Column("budget", sa.Integer(), nullable=False),
        sa.Column("products", sa.JSON(), nullable=False),
        sa.Column("blocked", sa.JSON()),
        sa.Column("ozon_requests", sa.JSON()),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("codes_loaded_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_referral_actions_user", "referral_actions", ["user_id", "created_at"])
    op.create_index("ix_referral_actions_preview", "referral_actions", ["preview_id"], unique=True)
    op.create_table(
        "referral_codes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("action_id", sa.Uuid(), sa.ForeignKey("referral_actions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("loaded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_referral_codes_action_code", "referral_codes", ["action_id", "code"], unique=True)
    op.create_table(
        "referral_rewards",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("participant_id", sa.Uuid(), sa.ForeignKey("referral_participants.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("code_id", sa.Uuid(), sa.ForeignKey("referral_codes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_referral_rewards_code", "referral_rewards", ["code_id"], unique=True)
    op.create_index("ix_referral_rewards_participant", "referral_rewards", ["user_id", "participant_id"])


def downgrade() -> None:
    op.drop_table("referral_rewards")
    op.drop_table("referral_codes")
    op.drop_table("referral_actions")
    op.drop_column("referral_events", "reward_id")
    op.drop_column("referral_programs", "reward_value")
    op.drop_column("referral_programs", "reward_type")
    op.drop_column("referral_programs", "reward_every")
