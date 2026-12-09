import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=256)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str
    created_at: datetime
    has_password: bool = True
    google_connected: bool = False


class AuthProvidersOut(BaseModel):
    google: bool


class DeleteAccountRequest(BaseModel):
    password: str | None = Field(default=None, min_length=1, max_length=256)
    confirm_email: EmailStr | None = None
