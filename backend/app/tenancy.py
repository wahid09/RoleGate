"""Multi-tenancy: organizations, memberships and organization-scoped permissions.

How it fits together
--------------------
* A person can belong to several organizations. Each Membership has ONE role.
* A role's permissions only count inside that organization. The person's global roles (the ones
  RoleGate already had) keep working everywhere, so existing users and platform admins behave as before.
* The access token carries the ACTIVE organization (`org_id`, `org_slug`). `perms` in the token is
  global permissions + the role's permissions in that organization. Switching organizations means
  asking for a new token (`POST /orgs/{id}/switch`).
* Other services read `org_id` from the verified token and filter their own data with it.
"""

import re
from datetime import datetime

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import ForeignKey, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from . import models

# --- permissions that only make sense inside an organization --------------------------------------
ORG_PERMISSIONS = {
    "org:update": "Rename the organization",
    "org:delete": "Delete the organization",
    "members:read": "See who is in the organization",
    "members:manage": "Add people, change roles and remove people",
    "org_owners:manage": "Appoint or remove owners",
}
# platform-level permissions (held through ordinary global roles)
PLATFORM_PERMISSIONS = {
    "organizations:read": "List every organization",
    "organizations:create": "Create organizations",
    "organizations:manage": "Manage any organization, even without being a member",
}
ALL_PERMISSIONS = {**ORG_PERMISSIONS, **PLATFORM_PERMISSIONS}

OWNER = "org_owner"
# role name -> permissions. Seeded by ensure_org_roles(); admins can edit them on the Roles page afterwards.
ORG_ROLES = {
    OWNER: ["org:update", "org:delete", "members:read", "members:manage", "org_owners:manage"],
    "org_admin": ["org:update", "members:read", "members:manage"],
    "org_member": ["members:read"],
}
DEFAULT_ROLE = "org_member"


def ensure_org_roles(db: Session) -> None:
    """Create the organization permissions and the three starter roles if they are missing. Idempotent."""
    perms: dict[str, models.Permission] = {}
    for code in ALL_PERMISSIONS:
        perm = db.scalar(select(models.Permission).where(models.Permission.code == code))
        if not perm:
            perm = models.Permission(code=code)
            db.add(perm)
        perms[code] = perm
    db.flush()
    for name, codes in ORG_ROLES.items():
        role = db.scalar(select(models.Role).where(models.Role.name == name))
        if not role:
            db.add(models.Role(name=name, permissions=[perms[c] for c in codes]))
    db.flush()


def org_role_names(db: Session) -> set[str]:
    """Roles you may hand out inside an organization: the starter roles, plus any role whose name starts with `org_`."""
    names = set(db.scalars(select(models.Role.name)))
    return {n for n in names if n in ORG_ROLES or n.startswith("org_")}


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:50].strip("-")


# --- membership lookups -----------------------------------------------------------------------------
def get_membership(db: Session, user_id: int, org_id: int) -> models.Membership | None:
    return db.scalar(
        select(models.Membership).where(models.Membership.user_id == user_id, models.Membership.org_id == org_id)
    )


def memberships_of(db: Session, user_id: int, only_active: bool = True) -> list[models.Membership]:
    q = (
        select(models.Membership)
        .join(models.Organization)
        .where(models.Membership.user_id == user_id)
        .order_by(models.Membership.id)
    )
    if only_active:
        q = q.where(models.Organization.is_active.is_(True))
    return list(db.scalars(q).unique())


def default_membership(db: Session, user) -> models.Membership | None:
    """Where a fresh login lands: the last organization used if it still works, else the oldest membership."""
    rows = memberships_of(db, user.id)
    if not rows:
        return None
    last = getattr(user, "last_org_id", None)
    return next((m for m in rows if m.org_id == last), rows[0])


def load_membership(db: Session, user, org_id) -> models.Membership | None:
    """The membership the token claims, re-checked on every request. If it was revoked or the
    organization was disabled, the person simply falls back to their global permissions."""
    if not isinstance(org_id, int):
        return None
    m = get_membership(db, user.id, org_id)
    return m if m and m.organization.is_active else None


def global_codes(user) -> set[str]:
    """Permissions through the person's global roles (the roles RoleGate had before organizations)."""
    return {p.code for r in user.roles for p in r.permissions}


def role_codes(membership: models.Membership | None) -> set[str]:
    if not membership or not membership.role:
        return set()
    return {p.code for p in membership.role.permissions}


def permissions_for(user) -> list[str]:
    """Effective permissions right now: global ones + the active organization's role."""
    return sorted(global_codes(user) | role_codes(getattr(user, "active_membership", None)))


def org_claims(membership: models.Membership | None) -> dict:
    if not membership:
        return {}
    return {"org_id": membership.org_id, "org_slug": membership.organization.slug}


def me_extras(user) -> dict:
    """Merge into the /auth/me response so the UI sees effective permissions and the active organization."""
    m = getattr(user, "active_membership", None)
    org = None
    if m:
        org = {
            "id": m.org_id,
            "name": m.organization.name,
            "slug": m.organization.slug,
            "role": m.role.name if m.role else None,
        }
    return {"permissions": permissions_for(user), "org": org}


# --- permission checks for the /orgs endpoints -----------------------------------------------------
def can_in_org(db: Session, user, org_id: int, code: str) -> bool:
    """True if you hold `code` through your role in THAT organization, or you are a platform manager."""
    if "organizations:manage" in global_codes(user):
        return True
    return code in role_codes(get_membership(db, user.id, org_id))


def require_in_org(db: Session, user, org_id: int, code: str) -> None:
    if not can_in_org(db, user, org_id, code):
        raise HTTPException(403, f"Missing permission in this organization: {code}")


def owner_count(db: Session, org_id: int) -> int:
    return db.scalar(
        select(func.count())
        .select_from(models.Membership)
        .join(models.Role, models.Membership.role_id == models.Role.id)
        .where(models.Membership.org_id == org_id, models.Role.name == OWNER)
    ) or 0


# --- FastAPI dependency for tenant-scoped endpoints --------------------------------------------------
def get_current_org_factory(get_current_user, get_db):
    """Build `get_current_org` from your own dependencies (kept as a factory so this module has no import cycle)."""

    def get_current_org(user=Depends(get_current_user)) -> models.Organization:
        m = getattr(user, "active_membership", None)
        if not m:
            raise HTTPException(400, "No active organization. Choose one first.")
        return m.organization

    return get_current_org


class TenantMixin:
    """Put this on any table that belongs to one organization:  class Order(TenantMixin, Base): ...

    Always filter with `scoped(query, Model, org)`; it is the one place the tenant rule lives.
    """

    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)


def scoped(query, model, org):
    """Restrict a SELECT to one organization. Forgetting this is the classic multi-tenant data leak."""
    return query.where(model.org_id == org.id)


# --- schemas ----------------------------------------------------------------------------------------------
class OrgCreate(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    slug: str | None = Field(default=None, max_length=50)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        s = slugify(v)
        if len(s) < 2:
            raise ValueError("Slug must have at least 2 letters or digits")
        return s


class OrgUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=80)
    is_active: bool | None = None


class OrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    slug: str
    is_active: bool
    created_at: datetime | None = None
    member_count: int = 0


class MyOrgOut(BaseModel):
    id: int
    name: str
    slug: str
    role: str | None
    current: bool


class MemberOut(BaseModel):
    user_id: int
    email: str
    full_name: str
    role: str | None
    joined_at: datetime | None = None


class MemberAdd(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    role: str = DEFAULT_ROLE


class MemberUpdate(BaseModel):
    role: str


def org_out(org: models.Organization) -> OrgOut:
    return OrgOut(
        id=org.id, name=org.name, slug=org.slug, is_active=org.is_active,
        created_at=org.created_at, member_count=len(org.memberships),
    )


def member_out(m: models.Membership) -> MemberOut:
    return MemberOut(
        user_id=m.user_id, email=m.user.email, full_name=m.user.full_name,
        role=m.role.name if m.role else None, joined_at=m.created_at,
    )
