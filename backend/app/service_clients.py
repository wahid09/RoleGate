"""Machine identities ("service clients") that get access tokens with the OAuth2 client-credentials grant.

A service client has a public client_id, a secret (shown once, stored only as a hash) and a list of
scopes. Scopes are ordinary permission codes (`orders:read`), so other services check them exactly like
user permissions.
"""

import secrets
from datetime import UTC, datetime
from hmac import compare_digest

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models
from .security import hash_token

SECRET_PREFIX = "rgs_"
CLIENT_PREFIX = "svc_"
SERVICE_PERMISSIONS = {
    "service_clients:read": "View service clients",
    "service_clients:create": "Create service clients",
    "service_clients:update": "Edit, disable and rotate service clients",
    "service_clients:delete": "Delete service clients",
}


def new_client_id() -> str:
    return CLIENT_PREFIX + secrets.token_hex(8)


def new_secret() -> str:
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def secret_matches(raw: str, stored_hash: str) -> bool:
    return compare_digest(hash_token(raw), stored_hash)


def user_permission_codes(user) -> set[str]:
    direct = getattr(user, "permissions", None)
    if direct is None:
        direct = {p for r in user.roles for p in getattr(r, "permissions", [])}
    return {p if isinstance(p, str) else p.code for p in direct}


def existing_codes(db: Session) -> set[str]:
    return set(db.scalars(select(models.Permission.code)))


def is_expired(client, now: datetime | None = None) -> bool:
    return bool(client.expires_at and client.expires_at <= (now or datetime.now(UTC)))


# ---------- schemas ----------
class ServiceClientCreate(BaseModel):
    name: str = Field(min_length=3, max_length=80)
    scopes: list[str] = Field(default_factory=list, max_length=100)
    expires_in_days: int | None = Field(default=None, ge=1, le=730)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @field_validator("scopes")
    @classmethod
    def _unique(cls, v: list[str]) -> list[str]:
        return sorted(set(v))


class ServiceClientUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=3, max_length=80)
    scopes: list[str] | None = Field(default=None, max_length=100)
    is_active: bool | None = None
    expires_at: datetime | None = None
    clear_expiry: bool = False

    @field_validator("scopes")
    @classmethod
    def _unique(cls, v):
        return None if v is None else sorted(set(v))


class ServiceClientOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    client_id: str
    scopes: list[str]
    is_active: bool
    secret_hint: str
    expires_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime
    expired: bool = False


class ServiceClientSecret(ServiceClientOut):
    """Returned once, when the client is created or its secret rotated."""

    client_secret: str


def to_out(client, **extra) -> dict:
    data = ServiceClientOut.model_validate(client).model_dump()
    data["expired"] = is_expired(client)
    data.update(extra)
    return data
