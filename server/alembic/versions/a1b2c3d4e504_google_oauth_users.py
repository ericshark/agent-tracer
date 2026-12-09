"""Allow Google OAuth users (nullable password_hash, unique google_sub).

Revision ID: a1b2c3d4e504
Revises: a1b2c3d4e503
Create Date: 2026-12-08
"""

import sqlalchemy as sa
from alembic import op

revision = "a1b2c3d4e504"
down_revision = "a1b2c3d4e503"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "password_hash",
            existing_type=sa.String(length=255),
            nullable=True,
        )
        batch_op.add_column(sa.Column("google_sub", sa.String(length=255), nullable=True))
        batch_op.create_index(op.f("ix_users_google_sub"), ["google_sub"], unique=True)


def downgrade() -> None:
    users_tbl = sa.table("users", sa.column("password_hash", sa.String(255)))
    op.execute(
        users_tbl.update()
        .where(users_tbl.c.password_hash.is_(None))
        .values(password_hash="!oauth-only")
    )
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_index(op.f("ix_users_google_sub"))
        batch_op.drop_column("google_sub")
        batch_op.alter_column(
            "password_hash",
            existing_type=sa.String(length=255),
            nullable=False,
        )
