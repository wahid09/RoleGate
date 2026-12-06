from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import audit, models
from ..database import get_db
from ..deps import require_permission
from ..security import hash_token
from ..service_clients import (
    ServiceClientCreate,
    ServiceClientOut,
    ServiceClientSecret,
    ServiceClientUpdate,
    existing_codes,
    new_client_id,
    new_secret,
    to_out,
    user_permission_codes,
)

router = APIRouter(prefix="/service-clients", tags=["service-clients"])


def _get(db: Session, client_pk: int) -> models.ServiceClient:
    client = db.get(models.ServiceClient, client_pk)
    if not client:
        raise HTTPException(404, "Service client not found")
    return client


def _check_scopes(db: Session, actor, scopes: list[str], already_granted: list[str] | None = None) -> None:
    """Scopes must exist, and you can only hand out scopes you hold yourself (no privilege escalation).

    Scopes the client already has may stay even if the editor does not hold them.
    """
    unknown = sorted(set(scopes) - existing_codes(db))
    if unknown:
        raise HTTPException(400, f"Unknown permission: {', '.join(unknown)}")
    held = user_permission_codes(actor)
    new = set(scopes) - set(already_granted or [])
    forbidden = sorted(new - held)
    if forbidden:
        raise HTTPException(403, f"You cannot grant permissions you do not have: {', '.join(forbidden)}")


@router.get("", response_model=list[ServiceClientOut])
def list_clients(db: Session = Depends(get_db), _=Depends(require_permission("service_clients:read"))):
    rows = db.scalars(select(models.ServiceClient).order_by(models.ServiceClient.name)).all()
    return [to_out(c) for c in rows]


@router.post("", response_model=ServiceClientSecret, status_code=201)
def create_client(
    body: ServiceClientCreate,
    request: Request,
    db: Session = Depends(get_db),
    actor: models.User = Depends(require_permission("service_clients:create")),
):
    _check_scopes(db, actor, body.scopes)
    raw = new_secret()
    client = models.ServiceClient(
        name=body.name,
        client_id=new_client_id(),
        secret_hash=hash_token(raw),
        secret_hint=raw[-4:],
        scopes=body.scopes,
        expires_at=datetime.now(UTC) + timedelta(days=body.expires_in_days) if body.expires_in_days else None,
        created_by_id=actor.id,
    )
    db.add(client)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A service client with this name already exists") from None
    audit.record(
        db, request, "service_client.created", actor=actor, target_type="service_client", target_id=client.id,
        detail={"name": client.name, "client_id": client.client_id, "scopes": client.scopes},
    )
    db.commit()
    return to_out(client, client_secret=raw)


@router.patch("/{client_pk}", response_model=ServiceClientOut)
def update_client(
    client_pk: int,
    body: ServiceClientUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: models.User = Depends(require_permission("service_clients:update")),
):
    client = _get(db, client_pk)
    before = {"name": client.name, "scopes": client.scopes, "is_active": client.is_active}
    if body.scopes is not None:
        _check_scopes(db, actor, body.scopes, already_granted=client.scopes)
        client.scopes = body.scopes
    if body.name is not None:
        client.name = body.name.strip()
    if body.is_active is not None:
        client.is_active = body.is_active
    if body.clear_expiry:
        client.expires_at = None
    elif body.expires_at is not None:
        client.expires_at = body.expires_at
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A service client with this name already exists") from None
    audit.record(
        db, request, "service_client.updated", actor=actor, target_type="service_client", target_id=client.id,
        detail={"before": before, "after": {"name": client.name, "scopes": client.scopes, "is_active": client.is_active}},
    )
    db.commit()
    return to_out(client)


@router.post("/{client_pk}/rotate-secret", response_model=ServiceClientSecret)
def rotate_secret(
    client_pk: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: models.User = Depends(require_permission("service_clients:update")),
):
    """Issue a new secret. The old one stops working immediately."""
    client = _get(db, client_pk)
    raw = new_secret()
    client.secret_hash = hash_token(raw)
    client.secret_hint = raw[-4:]
    audit.record(
        db, request, "service_client.secret_rotated", actor=actor, target_type="service_client", target_id=client.id,
        detail={"name": client.name},
    )
    db.commit()
    return to_out(client, client_secret=raw)


@router.delete("/{client_pk}")
def delete_client(
    client_pk: int,
    request: Request,
    db: Session = Depends(get_db),
    actor: models.User = Depends(require_permission("service_clients:delete")),
):
    client = _get(db, client_pk)
    audit.record(
        db, request, "service_client.deleted", actor=actor, target_type="service_client", target_id=client.id,
        detail={"name": client.name, "client_id": client.client_id},
    )
    db.delete(client)
    db.commit()
    return {"message": "Service client deleted"}
