"""слияние веток: цена для покупателя и очередь лесенки

Revision ID: 20261209_merge_customer_ladder
Revises: 20261209_customer_price, 20261209_ladder_queue
Create Date: 2026-12-09 17:41:04.102506
"""


revision = '20261209_merge_customer_ladder'
down_revision = ('20261209_customer_price', '20261209_ladder_queue')
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
