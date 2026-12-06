from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, models, tenancy
from ..database import get_db
from ..deps import get_current_user, require_permission
from ..tenancy import (
    MemberAdd,
    MemberOut,
    MemberUpdate,
    MyOrgOut,
    OrgCreate,
    OrgOut,
    OrgUpdate,
    member_out,
    org_out,
)
from . import auth as auth_router

router = APIRouter(prefix="/orgs", tags=["organizations"])


def _org(db: Session, org_id: int) -> models.Organization:
    org = db.get(models.Organization, org_id)
    if not org:
        raise HTTPException(404, "Organization not found")
    return org


def _role(db: Session, name: str) -> models.Role:
    if name not in tenancy.org_role_names(db):
        raise HTTPException(400, f"Unknown organization role: {name}")
    return db.scalar(select(models.Role).where(models.Role.name == name))


def _owner_gate(db: Session, actor, org_id: int, *role_names: str | None) -> None:
    """Touching the owner role (giving it, taking it away, removing an owner) needs owner-level rights."""
    if tenancy.OWNER in role_names:
        tenancy.require_in_org(db, actor, org_id, "org_owners:manage")


def _keep_an_owner(db: Session, org_id: int, leaving: models.Membership) -> None:
    if leaving.role and leaving.role.name == tenancy.OWNER and tenancy.owner_count(db, org_id) <= 1:
        raise HTTPException(409, "An organization needs at least one owner. Appoint another owner first.")


@router.get("/mine", response_model=list[MyOrgOut])
def my_orgs(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    current = getattr(user, "active_membership", None)
    return [
        MyOrgOut(
            id=m.org_id, name=m.organization.name, slug=m.organization.slug,
            role=m.role.name if m.role else None, current=bool(current and current.org_id == m.org_id),
        )
        for m in tenancy.memberships_of(db, user.id)
    ]


@router.get("", response_model=list[OrgOut])
def list_orgs(db: Session = Depends(get_db), _=Depends(require_permission("organizations:read"))):
    rows = db.scalars(select(models.Organization).order_by(models.Organization.name)).unique().all()
    return [org_out(o) for o in rows]


@router.post("", response_model=OrgOut, status_code=201)
def create_org(
    body: OrgCreate, request: Request, db: Session = Depends(get_db),
    actor: models.User = Depends(require_permission("organizations:create")),
):
    slug = body.slug or tenancy.slugify(body.name)
    if len(slug) < 2:
        raise HTTPException(422, "Could not make a slug from that name. Enter one.")
    org = models.Organization(name=body.name, slug=slug)
    org.memberships.append(models.Membership(user_id=actor.id, role=_role(db, tenancy.OWNER)))
    db.add(org)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "An organization with this slug already exists") from None
    audit.record(db, request, "org.created", actor=actor, target_type="organization", target_id=org.id,
                 detail={"name": org.name, "slug": org.slug})
    db.commit()
    return org_out(org)


@router.patch("/{org_id}", response_model=OrgOut)
def update_org(
    org_id: int, body: OrgUpdate, request: Request, db: Session = Depends(get_db),
    actor: models.User = Depends(get_current_user),
):
    org = _org(db, org_id)
    tenancy.require_in_org(db, actor, org_id, "org:update")
    before = {"name": org.name, "is_active": org.is_active}
    if body.name is not None:
        org.name = body.name.strip()
    if body.is_active is not None:
        if "organizations:manage" not in tenancy.global_codes(actor):
            raise HTTPException(403, "Only platform managers can disable an organization")
        org.is_active = body.is_active
    audit.record(db, request, "org.updated", actor=actor, target_type="organization", target_id=org.id,
                 detail={"before": before, "after": {"name": org.name, "is_active": org.is_active}})
    db.commit()
    return org_out(org)


@router.delete("/{org_id}")
def delete_org(org_id: int, request: Request, db: Session = Depends(get_db),
               actor: models.User = Depends(get_current_user)):
    org = _org(db, org_id)
    tenancy.require_in_org(db, actor, org_id, "org:delete")
    audit.record(db, request, "org.deleted", actor=actor, target_type="organization", target_id=org.id,
                 detail={"name": org.name, "slug": org.slug})
    db.delete(org)
    db.commit()
    return {"message": "Organization deleted"}


@router.post("/{org_id}/switch")
def switch_org(org_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    """Make this the active organization. Returns a fresh access token that carries it."""
    org = _org(db, org_id)
    m = tenancy.get_membership(db, user.id, org_id)
    if not m or not org.is_active:
        # same answer for "not a member" and "disabled", so organization ids cannot be probed
        raise HTTPException(403, "You are not a member of this organization")
    user.last_org_id = org_id
    db.commit()
    return {**auth_router._access(user, m), "org": {"id": org.id, "name": org.name, "slug": org.slug,
                                                   "role": m.role.name if m.role else None}}


# --- members ------------------------------------------------------------------------------------------------
@router.get("/{org_id}/members", response_model=list[MemberOut])
def list_members(org_id: int, db: Session = Depends(get_db), actor: models.User = Depends(get_current_user)):
    org = _org(db, org_id)
    tenancy.require_in_org(db, actor, org_id, "members:read")
    return [member_out(m) for m in sorted(org.memberships, key=lambda m: m.user.email)]


@router.post("/{org_id}/members", response_model=MemberOut, status_code=201)
def add_member(org_id: int, body: MemberAdd, request: Request, db: Session = Depends(get_db),
               actor: models.User = Depends(get_current_user)):
    _org(db, org_id)
    tenancy.require_in_org(db, actor, org_id, "members:manage")
    role = _role(db, body.role)
    _owner_gate(db, actor, org_id, role.name)
    user = db.scalar(select(models.User).where(models.User.email == body.email.strip().lower()))
    if not user:
        raise HTTPException(404, "No user with that email address")
    if tenancy.get_membership(db, user.id, org_id):
        raise HTTPException(409, "Already a member of this organization")
    m = models.Membership(org_id=org_id, user_id=user.id, role=role)
    db.add(m)
    db.flush()
    audit.record(db, request, "org.member_added", actor=actor, target_type="organization", target_id=org_id,
                 detail={"user_id": user.id, "email": user.email, "role": role.name})
    db.commit()
    return member_out(m)


@router.patch("/{org_id}/members/{user_id}", response_model=MemberOut)
def change_member_role(org_id: int, user_id: int, body: MemberUpdate, request: Request,
                       db: Session = Depends(get_db), actor: models.User = Depends(get_current_user)):
    _org(db, org_id)
    tenancy.require_in_org(db, actor, org_id, "members:manage")
    m = tenancy.get_membership(db, user_id, org_id)
    if not m:
        raise HTTPException(404, "Not a member of this organization")
    role = _role(db, body.role)
    before = m.role.name if m.role else None
    _owner_gate(db, actor, org_id, role.name, before)
    if before == tenancy.OWNER and role.name != tenancy.OWNER:
        _keep_an_owner(db, org_id, m)
    m.role = role
    audit.record(db, request, "org.member_role_changed", actor=actor, target_type="organization", target_id=org_id,
                 detail={"user_id": user_id, "from": before, "to": role.name})
    db.commit()
    return member_out(m)


@router.delete("/{org_id}/members/{user_id}")
def remove_member(org_id: int, user_id: int, request: Request, db: Session = Depends(get_db),
                  actor: models.User = Depends(get_current_user)):
    _org(db, org_id)
    m = tenancy.get_membership(db, user_id, org_id)
    if not m:
        raise HTTPException(404, "Not a member of this organization")
    if user_id != actor.id:  # leaving yourself needs no permission
        tenancy.require_in_org(db, actor, org_id, "members:manage")
        _owner_gate(db, actor, org_id, m.role.name if m.role else None)
    _keep_an_owner(db, org_id, m)
    audit.record(db, request, "org.member_removed", actor=actor, target_type="organization", target_id=org_id,
                 detail={"user_id": user_id, "email": m.user.email, "self": user_id == actor.id})
    db.delete(m)
    db.commit()
    return {"message": "Member removed"}
