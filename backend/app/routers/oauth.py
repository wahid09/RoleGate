import base64
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, keys, models
from ..config import settings
from ..database import get_db
from ..ratelimit import rate_limit
from ..security import create_access_token, hash_token
from ..service_clients import existing_codes, is_expired, secret_matches

router = APIRouter(prefix="/oauth", tags=["oauth"])

_DUMMY_HASH = hash_token("not-a-real-secret")  # keeps timing similar for unknown client ids


def _error(status: int, code: str, description: str, **headers) -> JSONResponse:
    return JSONResponse(
        {"error": code, "error_description": description},
        status_code=status,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache", **headers},
    )


def _basic(request: Request) -> tuple[str | None, str | None]:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        try:
            user, _, pwd = base64.b64decode(header[6:]).decode().partition(":")
            return user, pwd
        except ValueError:
            return None, None
    return None, None


@router.post("/token", dependencies=[Depends(rate_limit("oauth-token", 60, 60))])
def token(
    request: Request,
    grant_type: str = Form(default=""),
    client_id: str | None = Form(default=None),
    client_secret: str | None = Form(default=None),
    scope: str | None = Form(default=None),
    db: Session = Depends(get_db),
):
    """OAuth2 client-credentials grant. Credentials come in the form body or an HTTP Basic header."""
    if grant_type != "client_credentials":
        return _error(400, "unsupported_grant_type", "Only client_credentials is supported")
    if settings.ALGORITHM != keys.ALG:
        return _error(503, "server_error", "Service tokens need ALGORITHM=RS256 on the server")

    b_id, b_secret = _basic(request)
    client_id, client_secret = client_id or b_id, client_secret or b_secret
    invalid = _error(401, "invalid_client", "Invalid client credentials", **{"WWW-Authenticate": "Basic"})
    if not client_id or not client_secret:
        return invalid

    client = db.scalar(select(models.ServiceClient).where(models.ServiceClient.client_id == client_id))
    ok = secret_matches(client_secret, client.secret_hash if client else _DUMMY_HASH)
    if not client or not ok or not client.is_active or is_expired(client):
        audit.record(
            db, request, "service_client.auth_failed", target_type="service_client",
            target_id=client.id if client else None,
            detail={"client_id": client_id[:40], "reason": _reason(client, ok)},
        )
        db.commit()
        return invalid

    # Scopes = what the client may have, narrowed by the request, minus permissions that no longer exist.
    allowed = set(client.scopes) & existing_codes(db)
    if scope and scope.strip():
        requested = set(scope.split())
        if not requested <= set(client.scopes):
            return _error(400, "invalid_scope", "Requested scope is not granted to this client")
        granted = sorted(requested & allowed)
    else:
        granted = sorted(allowed)

    now = datetime.now(UTC)
    if client.last_used_at is None or now - client.last_used_at > timedelta(minutes=1):
        client.last_used_at = now  # not on every call, to avoid a write per request
        db.commit()

    lifetime = settings.SERVICE_TOKEN_EXPIRE_MINUTES
    access = create_access_token(
        client.client_id,
        {"typ": "service", "client_id": client.client_id, "client_name": client.name,
         "roles": [], "perms": granted, "scope": " ".join(granted)},
        expires_minutes=lifetime,
    )
    return JSONResponse(
        {"access_token": access, "token_type": "bearer", "expires_in": lifetime * 60, "scope": " ".join(granted)},
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _reason(client, ok: bool) -> str:
    if client is None:
        return "unknown_client"
    if not ok:
        return "bad_secret"
    return "disabled" if not client.is_active else "expired"
