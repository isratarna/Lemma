"""note checker

AI note checker findings (``note_feedback``) and the record that a pad was checked
(``note_checks``). Neither table touches ``margin_notes``.

Revision ID: 0005
Revises: 0004
Create Date: 2026-11-22 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "note_feedback",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("suggestion", sa.Text(), nullable=False),
        sa.Column("slide_ids", JSON, nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("note_hash", sa.String(length=64), nullable=False),
        sa.Column("dismissed", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("page >= 1", name=op.f("ck_note_feedback_page_positive")),
        sa.CheckConstraint(
            "severity IN ('error', 'warning', 'info')",
            name=op.f("ck_note_feedback_severity_valid"),
        ),
        sa.CheckConstraint("side IN ('left', 'right')", name=op.f("ck_note_feedback_side_valid")),
        sa.CheckConstraint(
            "status IN ('ok', 'issue', 'uncertain')", name=op.f("ck_note_feedback_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_note_feedback_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_note_feedback_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_note_feedback")),
    )
    with op.batch_alter_table("note_feedback", schema=None) as batch_op:
        batch_op.create_index(
            "ix_note_feedback_user_id_document_id", ["user_id", "document_id"], unique=False
        )

    op.create_table(
        "note_checks",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("note_hash", sa.String(length=64), nullable=False),
        sa.Column("ink_checked", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["documents.id"],
            name=op.f("fk_note_checks_document_id_documents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_note_checks_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "user_id", "document_id", "page", "side", name=op.f("pk_note_checks")
        ),
    )


def downgrade() -> None:
    op.drop_table("note_checks")
    with op.batch_alter_table("note_feedback", schema=None) as batch_op:
        batch_op.drop_index("ix_note_feedback_user_id_document_id")
    op.drop_table("note_feedback")
