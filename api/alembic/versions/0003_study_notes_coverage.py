"""study notes, coverage

New ``note_sections`` table (generated study notes with slide citations), and
``topic_slides.source`` to record slides the topic model left out and that were backfilled.

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-20 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "note_sections",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("topic_id", sa.Uuid(), nullable=True),
        sa.Column("heading", sa.String(length=200), nullable=False),
        sa.Column("order", sa.Integer(), nullable=False),
        sa.Column("points", JSON, nullable=False),
        sa.Column("skipped", JSON, nullable=False),
        sa.Column("invalid_refs", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["course_id"],
            ["courses.id"],
            name=op.f("fk_note_sections_course_id_courses"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["topic_id"],
            ["topics.id"],
            name=op.f("fk_note_sections_topic_id_topics"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_note_sections")),
    )
    with op.batch_alter_table("note_sections", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_note_sections_course_id"), ["course_id"], unique=False)

    with op.batch_alter_table("topic_slides", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("source", sa.String(length=16), server_default="model", nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("topic_slides", schema=None) as batch_op:
        batch_op.drop_column("source")

    with op.batch_alter_table("note_sections", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_note_sections_course_id"))

    op.drop_table("note_sections")
