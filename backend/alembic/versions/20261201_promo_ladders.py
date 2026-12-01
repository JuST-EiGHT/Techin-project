"""Лесенка акций (шаг 9.2): лесенки, версии плана, ступени, отправки; настройки лесенки; зачёркнутая в price_changes

Revision ID: 20261201_promo_ladders
Revises: 20261128_referral_rewards
Create Date: 2026-12-01
"""

import sqlalchemy as sa

from alembic import op

revision = "20261201_promo_ladders"
down_revision = "20261128_referral_rewards"
branch_labels = None
depends_on = None

SETTINGS = (
    ("ladder_anchor_pct", sa.Numeric(5, 2)), ("ladder_step_pct", sa.Numeric(5, 2)),
    ("ladder_raise_target_pct", sa.Numeric(5, 2)), ("ladder_raise_step_pct", sa.Numeric(5, 2)),
    ("ladder_raise_every_days", sa.Integer()),
)


def upgrade() -> None:
    for name, type_ in SETTINGS:
        op.add_column("user_settings", sa.Column(name, type_))
    op.add_column("price_changes", sa.Column("old_price_before", sa.Numeric(12, 2)))
    op.add_column("price_changes", sa.Column("old_price_after", sa.Numeric(12, 2)))

    op.create_table(
        "promo_ladders",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_id", sa.Uuid(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("close_note", sa.Text()),
    )
    op.create_index("ix_promo_ladders_user", "promo_ladders", ["user_id", "created_at"])
    op.create_index("uq_promo_ladders_open", "promo_ladders", ["product_id"], unique=True,
                    postgresql_where=sa.text("closed_at IS NULL"), sqlite_where=sa.text("closed_at IS NULL"))

    op.create_table(
        "promo_ladder_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("ladder_id", sa.Uuid(), sa.ForeignKey("promo_ladders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("no", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(16), nullable=False),
        sa.Column("settings", sa.JSON(), nullable=False),
        sa.Column("basis", sa.JSON(), nullable=False),
        sa.Column("note", sa.Text()),
        sa.UniqueConstraint("ladder_id", "no", name="uq_promo_ladder_versions_no"),
    )
    op.create_index("ix_promo_ladder_versions_ladder_id", "promo_ladder_versions", ["ladder_id"])

    op.create_table(
        "promo_ladder_steps",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("version_id", sa.Uuid(), sa.ForeignKey("promo_ladder_versions.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("promotion_id", sa.Uuid(), sa.ForeignKey("promotions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("group_no", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(8), nullable=False),
        sa.Column("owner_order", sa.Integer()),
        sa.Column("auto_price", sa.Numeric(12, 2)),
        sa.Column("owner_price", sa.Numeric(12, 2)),
        sa.Column("price", sa.Numeric(12, 2)),
        sa.Column("binding", sa.String(16)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("margin", sa.Numeric(7, 2)),
        sa.Column("profit", sa.Numeric(12, 2)),
        sa.Column("max_price", sa.Numeric(12, 2)),
    )
    op.create_index("ix_promo_ladder_steps_version_id", "promo_ladder_steps", ["version_id"])

    op.create_table(
        "promo_ladder_actions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_id", sa.Uuid(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ladder_id", sa.Uuid(), sa.ForeignKey("promo_ladders.id", ondelete="SET NULL")),
        sa.Column("version_id", sa.Uuid(), sa.ForeignKey("promo_ladder_versions.id", ondelete="SET NULL")),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("batch_no", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("promotion_id", sa.Uuid(), sa.ForeignKey("promotions.id", ondelete="SET NULL")),
        sa.Column("price", sa.Numeric(12, 2)),
        sa.Column("old_price", sa.Numeric(12, 2)),
        sa.Column("current", sa.Numeric(12, 2)),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("errors", sa.JSON()),
        sa.Column("warnings", sa.JSON()),
        sa.Column("fresh", sa.JSON()),
        sa.Column("price_change_id", sa.Uuid(), sa.ForeignKey("price_changes.id")),
        sa.Column("message", sa.Text()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_promo_ladder_actions_batch", "promo_ladder_actions", ["batch_id"])
    op.create_index("ix_promo_ladder_actions_product", "promo_ladder_actions", ["product_id", "created_at"])


def downgrade() -> None:
    op.drop_table("promo_ladder_actions")
    op.drop_table("promo_ladder_steps")
    op.drop_table("promo_ladder_versions")
    op.drop_index("uq_promo_ladders_open", table_name="promo_ladders")
    op.drop_table("promo_ladders")
    op.drop_column("price_changes", "old_price_after")
    op.drop_column("price_changes", "old_price_before")
    for name, _ in reversed(SETTINGS):
        op.drop_column("user_settings", name)
