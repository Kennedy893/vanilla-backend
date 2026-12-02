"""Allow quality-check event lot role.

Revision ID: c19a2d4f7b10
Revises: 3da560be9825
Create Date: 2026-12-02

"""
from typing import Sequence, Union

from alembic import op


revision: str = "c19a2d4f7b10"
down_revision: Union[str, Sequence[str], None] = "3da560be9825"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("event_lot_role", "event_lots", type_="check")
    op.create_check_constraint(
        "event_lot_role",
        "event_lots",
        "role IN ('input', 'output', 'transferred', 'checked')",
    )


def downgrade() -> None:
    op.drop_constraint("event_lot_role", "event_lots", type_="check")
    op.create_check_constraint(
        "event_lot_role",
        "event_lots",
        "role IN ('input', 'output', 'transferred')",
    )