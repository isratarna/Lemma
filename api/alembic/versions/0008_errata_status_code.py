"""errata status and verifier code output

Add ``status``, ``program``, and ``output`` columns to ``slide_issues`` so errata items can be
confirmed or dismissed and display the re-computation script and output.

Revision ID: 0008
Revises: 0007
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("slide_issues", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("status", sa.String(length=16), nullable=False, server_default="open")
        )
        batch_op.add_column(sa.Column("program", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("output", sa.Text(), nullable=True))
        batch_op.create_check_constraint(
            op.f("ck_slide_issues_status_valid"),
            "status IN ('open', 'confirmed', 'dismissed')",
        )
    op.execute("UPDATE slide_issues SET status = 'dismissed' WHERE dismissed")


def downgrade() -> None:
    with op.batch_alter_table("slide_issues", schema=None) as batch_op:
        batch_op.drop_constraint(op.f("ck_slide_issues_status_valid"), type_="check")
        batch_op.drop_column("output")
        batch_op.drop_column("program")
        batch_op.drop_column("status")
