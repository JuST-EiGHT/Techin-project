"""План общей цены товара и история порогов акций (шаг 9.2b, этап 3)

limit_plans / _versions / _steps / _actions — план предельной цены: версии, ступени на момент сохранения, отправки.
promotion_threshold_snapshots — порог акции для товара при каждом изменении.
promotion_products.price_before_auto_add — цена до автодобавления Ozon.

Revision ID: 20261224_limit_plans
Revises: 20261217_storage_cap_days
Create Date: 2026-12-24
"""

import sqlalchemy as sa

from alembic import op

revision = "20261224_limit_plans"
down_revision = "20261217_storage_cap_days"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("limit_plans",
    sa.Column("id", sa.Uuid(), nullable=False),
    sa.Column("user_id", sa.Uuid(), nullable=False),
    sa.Column("product_id", sa.Uuid(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
    sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_index("ix_limit_plans_user", "limit_plans", ["user_id", "created_at"], unique=False)
    op.create_index("uq_limit_plans_open", "limit_plans", ["product_id"], unique=True, postgresql_where=sa.text("closed_at IS NULL"), sqlite_where=sa.text("closed_at IS NULL"))
    op.create_table("promotion_threshold_snapshots",
    sa.Column("id", sa.Uuid(), nullable=False),
    sa.Column("promotion_id", sa.Uuid(), nullable=False),
    sa.Column("product_id", sa.Uuid(), nullable=False),
    sa.Column("snapshot_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("threshold", sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column("price_max_boost", sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column("participating", sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
    sa.ForeignKeyConstraint(["promotion_id"], ["promotions.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_index("ix_promotion_threshold_snapshots_pair", "promotion_threshold_snapshots", ["promotion_id", "product_id", "snapshot_at"], unique=False)
    op.create_table("limit_plan_versions",
    sa.Column("id", sa.Uuid(), nullable=False),
    sa.Column("plan_id", sa.Uuid(), nullable=False),
    sa.Column("no", sa.Integer(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("mode", sa.String(length=8), nullable=False),
    sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column("hold_days", sa.Integer(), nullable=False),
    sa.Column("days", sa.JSON(), nullable=False),
    sa.Column("skip", sa.JSON(), nullable=False),
    sa.Column("cycle_from", sa.DateTime(timezone=True), nullable=False),
    sa.Column("cycle_kept", sa.Boolean(), nullable=False),
    sa.Column("basis", sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(["plan_id"], ["limit_plans.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("plan_id", "no", name="uq_limit_plan_versions_no")
    )
    op.create_index(op.f("ix_limit_plan_versions_plan_id"), "limit_plan_versions", ["plan_id"], unique=False)
    op.create_table("limit_plan_actions",
    sa.Column("id", sa.Uuid(), nullable=False),
    sa.Column("user_id", sa.Uuid(), nullable=False),
    sa.Column("product_id", sa.Uuid(), nullable=False),
    sa.Column("version_id", sa.Uuid(), nullable=False),
    sa.Column("current", sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column("goal", sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("status", sa.String(length=16), nullable=False),
    sa.Column("errors", sa.JSON(), nullable=True),
    sa.Column("warnings", sa.JSON(), nullable=True),
    sa.Column("fresh", sa.JSON(), nullable=True),
    sa.Column("expected", sa.JSON(), nullable=True),
    sa.Column("price_change_id", sa.Uuid(), nullable=True),
    sa.Column("message", sa.Text(), nullable=True),
    sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(["price_change_id"], ["price_changes.id"], ),
    sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
    sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    sa.ForeignKeyConstraint(["version_id"], ["limit_plan_versions.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_index("ix_limit_plan_actions_product", "limit_plan_actions", ["product_id", "created_at"], unique=False)
    op.create_table("limit_plan_steps",
    sa.Column("id", sa.Uuid(), nullable=False),
    sa.Column("version_id", sa.Uuid(), nullable=False),
    sa.Column("no", sa.Integer(), nullable=False),
    sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=False),
    sa.Column("enter_day", sa.Date(), nullable=False),
    sa.Column("exit_day", sa.Date(), nullable=True),
    sa.Column("margin", sa.Numeric(precision=7, scale=2), nullable=True),
    sa.Column("profit", sa.Numeric(precision=12, scale=2), nullable=True),
    sa.Column("boost", sa.Numeric(precision=6, scale=2), nullable=True),
    sa.Column("promotions", sa.JSON(), nullable=False),
    sa.ForeignKeyConstraint(["version_id"], ["limit_plan_versions.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_index(op.f("ix_limit_plan_steps_version_id"), "limit_plan_steps", ["version_id"], unique=False)
    op.add_column("promotion_products", sa.Column("price_before_auto_add", sa.Numeric(precision=12, scale=2), nullable=True))


def downgrade() -> None:
    op.drop_column("promotion_products", "price_before_auto_add")
    op.drop_index(op.f("ix_limit_plan_steps_version_id"), table_name="limit_plan_steps")
    op.drop_table("limit_plan_steps")
    op.drop_index("ix_limit_plan_actions_product", table_name="limit_plan_actions")
    op.drop_table("limit_plan_actions")
    op.drop_index(op.f("ix_limit_plan_versions_plan_id"), table_name="limit_plan_versions")
    op.drop_table("limit_plan_versions")
    op.drop_index("ix_promotion_threshold_snapshots_pair", table_name="promotion_threshold_snapshots")
    op.drop_table("promotion_threshold_snapshots")
    op.drop_index("uq_limit_plans_open", table_name="limit_plans", postgresql_where=sa.text("closed_at IS NULL"), sqlite_where=sa.text("closed_at IS NULL"))
    op.drop_index("ix_limit_plans_user", table_name="limit_plans")
    op.drop_table("limit_plans")
