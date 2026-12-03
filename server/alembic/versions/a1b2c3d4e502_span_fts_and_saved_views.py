"""Add span full-text search vector and saved_views table.

Revision ID: a1b2c3d4e502
Revises: a1b2c3d4e501
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a1b2c3d4e502"
down_revision = "a1b2c3d4e501"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "saved_views",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "filters",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
    )
    op.create_index("ix_saved_views_project_id", "saved_views", ["project_id"])
    op.create_index(
        "ix_saved_views_project_created",
        "saved_views",
        ["project_id", "created_at"],
    )

    if op.get_context().dialect.name == "postgresql":
        op.execute("ALTER TABLE saved_views ENABLE ROW LEVEL SECURITY")
        op.execute(
            """
            ALTER TABLE spans
            ADD COLUMN search_vector tsvector
            GENERATED ALWAYS AS (
                to_tsvector(
                    'english',
                    coalesce(name, '') || ' ' ||
                    coalesce(model, '') || ' ' ||
                    coalesce(error_message, '') || ' ' ||
                    coalesce(left(input #>> '{}', 8192), '') || ' ' ||
                    coalesce(left(output #>> '{}', 8192), '')
                )
            ) STORED
            """
        )
        op.execute("CREATE INDEX ix_spans_search_vector ON spans USING GIN (search_vector)")


def downgrade() -> None:
    if op.get_context().dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_spans_search_vector")
        op.execute("ALTER TABLE spans DROP COLUMN IF EXISTS search_vector")
    op.drop_table("saved_views")
