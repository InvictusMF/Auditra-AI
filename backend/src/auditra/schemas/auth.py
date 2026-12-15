"""Pydantic request and response schemas for Batch 2 authentication and account state."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_serializer

AccountRole = Literal["ADMIN", "AUDITOR", "DEALER"]
AccountStatus = Literal["pending_activation", "active", "disabled"]


def _serialize_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    utc_value = (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )
    return utc_value.isoformat().replace("+00:00", "Z")


class AuthAccountDto(BaseModel):
    """Public account representation returned by auth and admin endpoints."""

    user_id: str
    email: str
    full_name: str
    role: AccountRole
    status: AccountStatus
    outlet_id: str | None = None
    outlet_name: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    disabled_at: datetime | None = None

    @field_serializer("created_at", "updated_at", "disabled_at")
    def _serialize_dt(self, value: datetime | None) -> str | None:
        return _serialize_utc(value)


class AuthSessionResponse(BaseModel):
    """Session login, `/me`, and password-rotation response payload."""

    account: AuthAccountDto
    csrf_token: str


class LoginRequest(BaseModel):
    """Email and password login request."""

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class ChangePasswordRequest(BaseModel):
    """Authenticated password change request."""

    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class ActivationValidationResponse(BaseModel):
    """Non-consuming activation token validation payload."""

    valid: bool
    email: str
    full_name: str
    expires_at: datetime
    password_policy: str | None = None

    @field_serializer("expires_at")
    def _serialize_exp(self, value: datetime) -> str:
        res = _serialize_utc(value)
        assert res is not None
        return res


class ActivateAccountRequest(BaseModel):
    """Single-use activation completion payload."""

    token: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=256)


class ActivateAccountResponse(BaseModel):
    """Account activation completion receipt."""

    activated: Literal[True] = True
