"""Pin evaluator definitions, case metadata and approved dataset baselines."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "a1b2c3d4e506"
down_revision = "a1b2c3d4e505"


def upgrade():
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")
    op.add_column("experiments", sa.Column("evaluator_snapshot", json_type))
    op.add_column("experiments", sa.Column("case_revision", sa.String(64)))
    op.add_column("experiment_items", sa.Column("case_metadata", json_type))
    op.create_table(
        "experiment_baselines",
        sa.Column(
            "dataset_id",
            sa.Uuid(),
            sa.ForeignKey("datasets.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "experiment_id",
            sa.Uuid(),
            sa.ForeignKey("experiments.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )


def downgrade():
    op.drop_table("experiment_baselines")
    op.drop_column("experiment_items", "case_metadata")
    op.drop_column("experiments", "case_revision")
    op.drop_column("experiments", "evaluator_snapshot")
