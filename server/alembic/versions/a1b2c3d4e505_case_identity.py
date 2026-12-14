"""Preserve case identity independently of the live dataset."""

import sqlalchemy as sa
from alembic import op

revision = "a1b2c3d4e505"
down_revision = "a1b2c3d4e504"


def upgrade():
    op.add_column("experiment_items", sa.Column("case_id", sa.String(200)))
    op.execute(
        "UPDATE experiment_items SET case_id = 'dataset:' || CAST(dataset_item_id AS VARCHAR) WHERE dataset_item_id IS NOT NULL"
    )


def downgrade():
    op.drop_column("experiment_items", "case_id")
