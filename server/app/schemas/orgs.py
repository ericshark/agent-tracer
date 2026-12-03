import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

OrgRole = Literal["owner", "admin", "member", "viewer"]


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str | None = Field(default=None, min_length=2, max_length=120, pattern="^[a-z0-9-]+$")


class OrganizationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    created_at: datetime
    my_role: OrgRole | None = None
    member_count: int = 0


class OrgMemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    name: str
    role: OrgRole
    created_at: datetime


class OrgMemberRoleUpdate(BaseModel):
    role: OrgRole


class OrgInviteCreate(BaseModel):
    email: EmailStr
    role: OrgRole = "member"
    expires_in_hours: int = Field(default=168, ge=1, le=720)


class OrgInviteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    email: str
    role: OrgRole
    invited_by: uuid.UUID | None
    expires_at: datetime
    accepted_at: datetime | None
    created_at: datetime


class OrgInviteCreatedOut(OrgInviteOut):
    token: str


class OrgInviteAccept(BaseModel):
    token: str = Field(min_length=8, max_length=256)


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    project_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    actor_email: str | None = None
    actor_name: str | None = None
    action: str
    resource_type: str
    resource_id: str | None
    metadata: dict[str, Any] | None = None
    created_at: datetime


class AuditLogList(BaseModel):
    items: list[AuditLogOut]
    total: int
    limit: int
    offset: int
