"""Add organizations, RBAC memberships, invites, audit logs, and project.organization_id.

Revision ID: a1b2c3d4e503
Revises: a1b2c3d4e502
Create Date: 2026-12-03
"""

import uuid
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "a1b2c3d4e503"
down_revision = "a1b2c3d4e502"
branch_labels = None
depends_on = None


def _as_uuid(raw) -> uuid.UUID:
    return raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw))


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False, unique=True),
    )
    op.create_index("ix_organizations_slug", "organizations", ["slug"], unique=True)

    op.create_table(
        "organization_members",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=16), nullable=False, server_default="member"),
        sa.UniqueConstraint("organization_id", "user_id", name="uq_org_member"),
    )
    op.create_index(
        "ix_organization_members_organization_id", "organization_members", ["organization_id"]
    )
    op.create_index("ix_organization_members_user_id", "organization_members", ["user_id"])

    op.create_table(
        "organization_invites",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False, server_default="member"),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column(
            "invited_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_organization_invites_organization_id", "organization_invites", ["organization_id"]
    )
    op.create_index(
        "ix_organization_invites_token_hash", "organization_invites", ["token_hash"], unique=True
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "organization_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "actor_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=64), nullable=True),
        sa.Column(
            "metadata",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
        ),
    )
    op.create_index("ix_audit_logs_organization_id", "audit_logs", ["organization_id"])
    op.create_index("ix_audit_logs_project_id", "audit_logs", ["project_id"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"])
    op.create_index(
        "ix_audit_logs_org_created", "audit_logs", ["organization_id", "created_at"]
    )

    # Add nullable projects.organization_id first so existing rows can be backfilled.
    op.add_column("projects", sa.Column("organization_id", sa.Uuid(), nullable=True))

    conn = op.get_bind()
    users_tbl = sa.table(
        "users",
        sa.column("id", sa.Uuid()),
        sa.column("name", sa.String(120)),
    )
    orgs_tbl = sa.table(
        "organizations",
        sa.column("id", sa.Uuid()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("name", sa.String(120)),
        sa.column("slug", sa.String(120)),
    )
    members_tbl = sa.table(
        "organization_members",
        sa.column("id", sa.Uuid()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("organization_id", sa.Uuid()),
        sa.column("user_id", sa.Uuid()),
        sa.column("role", sa.String(16)),
    )
    projects_tbl = sa.table(
        "projects",
        sa.column("id", sa.Uuid()),
        sa.column("owner_id", sa.Uuid()),
        sa.column("organization_id", sa.Uuid()),
    )

    now = datetime.now(UTC)
    existing_users = conn.execute(sa.select(users_tbl.c.id, users_tbl.c.name)).all()
    for raw_uid, raw_name in existing_users:
        uid = _as_uuid(raw_uid)
        org_id = uuid.uuid4()
        workspace_name = f"{(raw_name or 'Personal').strip()}'s Workspace"[:120]
        slug = f"personal-{uid.hex[:12]}"
        conn.execute(
            orgs_tbl.insert().values(
                id=org_id,
                created_at=now,
                name=workspace_name,
                slug=slug,
            )
        )
        conn.execute(
            members_tbl.insert().values(
                id=uuid.uuid4(),
                created_at=now,
                organization_id=org_id,
                user_id=uid,
                role="owner",
            )
        )
        conn.execute(
            projects_tbl.update()
            .where(projects_tbl.c.owner_id == uid, projects_tbl.c.organization_id.is_(None))
            .values(organization_id=org_id)
        )

    with op.batch_alter_table("projects") as batch_op:
        batch_op.alter_column("organization_id", existing_type=sa.Uuid(), nullable=False)
        batch_op.create_foreign_key(
            "fk_projects_organization_id",
            "organizations",
            ["organization_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch_op.create_index("ix_projects_organization_id", ["organization_id"])

    if op.get_context().dialect.name == "postgresql":
        for table in (
            "organizations",
            "organization_members",
            "organization_invites",
            "audit_logs",
        ):
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    with op.batch_alter_table("projects") as batch_op:
        batch_op.drop_index("ix_projects_organization_id")
        batch_op.drop_constraint("fk_projects_organization_id", type_="foreignkey")
        batch_op.drop_column("organization_id")

    op.drop_table("audit_logs")
    op.drop_table("organization_invites")
    op.drop_table("organization_members")
    op.drop_table("organizations")
