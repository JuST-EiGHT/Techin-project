"""Отчёты Ozon «Внешний трафик» (шаг 11.3, в составе 11.8): файл и строки «по заказам» и «по источникам трафика»

Revision ID: 20261128_traffic_reports
Revises: 20261127_referral
Create Date: 2026-11-28
"""

import sqlalchemy as sa

from alembic import op

revision = "20261128_traffic_reports"
down_revision = "20261127_referral"
branch_labels = None
depends_on = None

LABELS = ("utm_source", "utm_medium", "campaign", "content", "term")


def _labels() -> list[sa.Column]:
    return [sa.Column(name, sa.String(200), nullable=False, server_default="") for name in LABELS]


def upgrade() -> None:
    op.create_table(
        "traffic_reports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("period_start", sa.Date()),
        sa.Column("period_end", sa.Date()),
        sa.Column("period_from_name", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("has_detail", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("rows_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("warnings", sa.JSON()),
        sa.Column("file_sha256", sa.String(64), nullable=False),
        sa.Column("file_size", sa.Integer(), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_traffic_reports_user", "traffic_reports", ["user_id", "kind", "uploaded_at"])
    op.create_index("ix_traffic_reports_sha", "traffic_reports", ["user_id", "file_sha256"])
    op.create_table(
        "traffic_order_rows",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("report_id", sa.Uuid(), sa.ForeignKey("traffic_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("sku", sa.BigInteger()),
        sa.Column("product_name", sa.String(500), nullable=False, server_default=""),
        *_labels(),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("qty", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2)),
        sa.Column("amount_no_promo", sa.Numeric(14, 2)),
        sa.Column("order_number", sa.String(64)),
    )
    op.create_index("ix_traffic_order_rows_report", "traffic_order_rows", ["report_id"])
    op.create_index("ix_traffic_order_rows_user_content", "traffic_order_rows", ["user_id", "content"])
    op.create_table(
        "traffic_source_rows",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("report_id", sa.Uuid(), sa.ForeignKey("traffic_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        *_labels(),
        sa.Column("page_type", sa.String(100), nullable=False, server_default=""),
        *[sa.Column(n, sa.Integer()) for n in ("sessions", "card_views", "cart", "favorites", "bounces", "duration_s",
                                               "session_qty")],
        sa.Column("session_sum", sa.Numeric(14, 2)),
        sa.Column("session_sum_no_promo", sa.Numeric(14, 2)),
        sa.Column("window_qty", sa.Integer()),
        sa.Column("window_sum", sa.Numeric(14, 2)),
        sa.Column("window_sum_no_promo", sa.Numeric(14, 2)),
    )
    op.create_index("ix_traffic_source_rows_report", "traffic_source_rows", ["report_id"])
    op.create_index("ix_traffic_source_rows_user_content", "traffic_source_rows", ["user_id", "content"])


def downgrade() -> None:
    op.drop_table("traffic_source_rows")
    op.drop_table("traffic_order_rows")
    op.drop_table("traffic_reports")
