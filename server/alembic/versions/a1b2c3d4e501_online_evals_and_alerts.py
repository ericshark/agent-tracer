"""Add online_eval_rules, alert_rules, and alert_events tables.

Revision ID: a1b2c3d4e501
Revises: 9c6d0139c8ef
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op

revision = "a1b2c3d4e501"
down_revision = "9c6d0139c8ef"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "online_eval_rules",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "evaluator_id",
            sa.Uuid(),
            sa.ForeignKey("evaluators.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("sample_rate", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("filter_name", sa.String(length=255), nullable=True),
        sa.Column("filter_environment", sa.String(length=64), nullable=True),
        sa.Column("filter_status", sa.String(length=16), nullable=True),
    )
    op.create_index("ix_online_eval_rules_project_id", "online_eval_rules", ["project_id"])
    op.create_index("ix_online_eval_rules_evaluator_id", "online_eval_rules", ["evaluator_id"])

    op.create_table(
        "alert_rules",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("metric", sa.String(length=32), nullable=False),
        sa.Column("score_name", sa.String(length=120), nullable=True),
        sa.Column("comparator", sa.String(length=8), nullable=False, server_default="gt"),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("window_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("cooldown_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("webhook_url", sa.String(length=512), nullable=False),
        sa.Column("webhook_secret_encrypted", sa.Text(), nullable=True),
        sa.Column("last_triggered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_alert_rules_project_id", "alert_rules", ["project_id"])

    op.create_table(
        "alert_events",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "alert_rule_id",
            sa.Uuid(),
            sa.ForeignKey("alert_rules.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("triggered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("metric_value", sa.Float(), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_alert_events_alert_rule_id", "alert_events", ["alert_rule_id"])
    op.create_index("ix_alert_events_project_id", "alert_events", ["project_id"])
    op.create_index("ix_alert_events_triggered_at", "alert_events", ["triggered_at"])
    op.create_index(
        "ix_alert_events_project_triggered",
        "alert_events",
        ["project_id", "triggered_at"],
    )

    if op.get_context().dialect.name == "postgresql":
        for table in ("online_eval_rules", "alert_rules", "alert_events"):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("alert_events")
    op.drop_table("alert_rules")
    op.drop_table("online_eval_rules")
