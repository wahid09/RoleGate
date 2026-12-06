import base64
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import keys, models, security
from app.config import settings
from app.database import SessionLocal
from app.main import app
from app.service_clients import SERVICE_PERMISSIONS

OTHER_PERMS = ["orders:read", "orders:update", "orders:delete"]


@pytest.fixture(autouse=True)
def rs256(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ALGORITHM", "RS256")
    monkeypatch.setattr(settings, "JWT_KEY_DIR", str(tmp_path / "keys"))
    keys.reset_cache()
    yield
    keys.reset_cache()


def _perm(db, code):
    perm = db.scalar(select(models.Permission).where(models.Permission.code == code))
    if not perm:
        perm = models.Permission(code=code)
        db.add(perm)
        db.flush()
    return perm


# def _user_with(email, codes, password="Passw0rd123"):
#     """A user whose only role holds exactly `codes`. Returns auth headers."""
#     with SessionLocal() as db:
#         role = models.Role(name=f"role-{email}", permissions=[_perm(db, c) for c in codes])
#         db.add(models.User(email=email, full_name="T", hashed_password=security.hash_password(password), roles=[role]))
#         db.commit()
#     r = TestClient(app).post("/api/auth/login", data={"username": email, "password": password})
#     return {"Authorization": f"Bearer {r.json()['access_token']}"}

def _user_with(email, codes, password="Passw0rd123"):
    """A user whose only role holds exactly `codes`. Returns auth headers."""
    with SessionLocal() as db:
        role = models.Role(name=f"role-{email}", permissions=[_perm(db, c) for c in codes])
        db.add(
            models.User(
                email=email,
                full_name="T",
                hashed_password=security.hash_password(password),
                email_verified=True,
                roles=[role],
            )
        )
        db.commit()
    r = TestClient(app).post("/api/auth/login", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}

@pytest.fixture
def admin(client):
    #return _user_with("admin@example.com", [*SERVICE_PERMISSIONS, *OTHER_PERMS, "users:read"])
    return _user_with("svcadmin@example.com", [*SERVICE_PERMISSIONS, *OTHER_PERMS, "users:read", "audit:read"])


def _create(client, admin, **over):
    body = {"name": "orders-service", "scopes": ["orders:read", "orders:update"], **over}
    r = client.post("/api/service-clients", json=body, headers=admin)
    assert r.status_code == 201, r.text
    return r.json()


def _token(client, c, **form):
    data = {"grant_type": "client_credentials", "client_id": c["client_id"], "client_secret": c["client_secret"], **form}
    return client.post("/api/oauth/token", data=data)

def _audit_items(client, headers):
    r = client.get("/api/audit-logs", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    return body["items"] if isinstance(body, dict) else body

def test_create_shows_the_secret_once_and_never_stores_it(client, admin):
    c = _create(client, admin)
    assert c["client_id"].startswith("svc_") and c["client_secret"].startswith("rgs_")
    assert c["secret_hint"] == c["client_secret"][-4:]
    listed = client.get("/api/service-clients", headers=admin).json()
    assert len(listed) == 1 and "client_secret" not in listed[0] and "secret_hash" not in listed[0]
    with SessionLocal() as db:
        row = db.scalar(select(models.ServiceClient))
        assert c["client_secret"] not in row.secret_hash and row.secret_hash == security.hash_token(c["client_secret"])


def test_token_exchange_issues_a_verifiable_service_token(client, admin):
    c = _create(client, admin)
    r = _token(client, c)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["token_type"] == "bearer" and body["expires_in"] == settings.SERVICE_TOKEN_EXPIRE_MINUTES * 60
    claims = keys.verify(body["access_token"], settings.JWT_AUDIENCE, settings.JWT_ISSUER)
    assert claims["sub"] == c["client_id"] and claims["typ"] == "service"
    assert claims["perms"] == ["orders:read", "orders:update"] and claims["roles"] == []
    assert body["scope"] == "orders:read orders:update"
    assert claims["exp"] - claims["iat"] == settings.SERVICE_TOKEN_EXPIRE_MINUTES * 60


def test_basic_auth_header_works(client, admin):
    c = _create(client, admin)
    pair = base64.b64encode(f"{c['client_id']}:{c['client_secret']}".encode()).decode()
    r = client.post("/api/oauth/token", data={"grant_type": "client_credentials"}, headers={"Authorization": f"Basic {pair}"})
    assert r.status_code == 200


def test_request_can_narrow_scopes_but_not_widen_them(client, admin):
    c = _create(client, admin)
    assert _token(client, c, scope="orders:read").json()["scope"] == "orders:read"
    bad = _token(client, c, scope="orders:read orders:delete")
    assert bad.status_code == 400 and bad.json()["error"] == "invalid_scope"


@pytest.mark.parametrize("mutate", ["wrong_secret", "unknown_client", "no_credentials"])
def test_bad_credentials_get_the_same_401(client, admin, mutate):
    c = _create(client, admin)
    if mutate == "wrong_secret":
        c["client_secret"] = "rgs_nope"
    elif mutate == "unknown_client":
        c["client_id"] = "svc_doesnotexist"
    else:
        c = {"client_id": "", "client_secret": ""}
    r = _token(client, c)
    assert r.status_code == 401 and r.json()["error"] == "invalid_client"
    assert r.headers["www-authenticate"] == "Basic"


def test_only_client_credentials_is_supported(client, admin):
    c = _create(client, admin)
    r = _token(client, c, grant_type="password")
    assert r.status_code == 400 and r.json()["error"] == "unsupported_grant_type"


def test_disabled_and_expired_clients_cannot_get_tokens(client, admin):
    c = _create(client, admin)
    client.patch(f"/api/service-clients/{c['id']}", json={"is_active": False}, headers=admin)
    assert _token(client, c).status_code == 401
    client.patch(f"/api/service-clients/{c['id']}", json={"is_active": True}, headers=admin)
    assert _token(client, c).status_code == 200
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    client.patch(f"/api/service-clients/{c['id']}", json={"expires_at": past}, headers=admin)
    assert _token(client, c).status_code == 401
    assert client.get("/api/service-clients", headers=admin).json()[0]["expired"] is True
    client.patch(f"/api/service-clients/{c['id']}", json={"clear_expiry": True}, headers=admin)
    assert _token(client, c).status_code == 200


# def test_failed_attempts_are_audited_without_the_secret(client, admin):
#     c = _create(client, admin)
#     _token(client, {**c, "client_secret": "rgs_wrongwrongwrong"})
#     items = _audit_items(client, admin)
#     actions = _audit_actions(client, admin)
#     assert actions.count("service_client.auth_failed") == 1
#     logs = client.get("/api/audit-logs", params={"action": "service_client.auth_failed"}).json()
#     assert logs["total"] == 1
#     assert logs["items"][0]["detail"] == {"client_id": c["client_id"], "reason": "bad_secret"}
#     assert "wrongwrong" not in str(logs)

def test_failed_attempts_are_audited_without_the_secret(client, admin):
    c = _create(client, admin)
    _token(client, {**c, "client_secret": "rgs_wrongwrongwrong"})
    items = _audit_items(client, admin)
    failed = [a for a in items if a["action"] == "service_client.auth_failed"]
    assert len(failed) == 1
    assert c["client_id"] in str(failed[0]) and "bad_secret" in str(failed[0])
    assert "wrongwrong" not in str(items)

def test_deleting_a_permission_removes_it_from_new_tokens(client, admin):
    c = _create(client, admin)
    with SessionLocal() as db:
        db.delete(db.scalar(select(models.Permission).where(models.Permission.code == "orders:update")))
        db.commit()
    assert _token(client, c).json()["scope"] == "orders:read"


def test_service_tokens_are_not_accepted_by_the_user_api(client, admin):
    c = _create(client, admin)
    tok = _token(client, c).json()["access_token"]
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_last_used_is_recorded(client, admin):
    c = _create(client, admin)
    assert client.get("/api/service-clients", headers=admin).json()[0]["last_used_at"] is None
    _token(client, c)
    assert client.get("/api/service-clients", headers=admin).json()[0]["last_used_at"] is not None


def test_rotating_the_secret_invalidates_the_old_one(client, admin):
    c = _create(client, admin)
    new = client.post(f"/api/service-clients/{c['id']}/rotate-secret", headers=admin).json()
    assert new["client_secret"] != c["client_secret"] and new["client_id"] == c["client_id"]
    assert _token(client, c).status_code == 401
    assert _token(client, new).status_code == 200


def test_scope_validation(client, admin):
    r = client.post("/api/service-clients", json={"name": "svc one", "scopes": ["nope:nothing"]}, headers=admin)
    assert r.status_code == 400 and "nope:nothing" in r.json()["detail"]


def test_you_cannot_grant_permissions_you_do_not_hold(client, admin):
    ops = _user_with("ops@example.com", ["service_clients:create", "service_clients:update", "orders:read"])
    r = client.post("/api/service-clients", json={"name": "greedy", "scopes": ["orders:read", "orders:delete"]}, headers=ops)
    assert r.status_code == 403 and "orders:delete" in r.json()["detail"]
    ok = client.post("/api/service-clients", json={"name": "modest", "scopes": ["orders:read"]}, headers=ops)
    assert ok.status_code == 201

    # an admin gives a client orders:delete; ops may keep it and remove it, but not add more
    c = _create(client, admin, name="powerful", scopes=["orders:read", "orders:delete"])
    keep = client.patch(f"/api/service-clients/{c['id']}", json={"scopes": ["orders:delete"]}, headers=ops)
    assert keep.status_code == 200
    add = client.patch(f"/api/service-clients/{c['id']}", json={"scopes": ["orders:delete", "orders:update"]}, headers=ops)
    assert add.status_code == 403


def test_name_must_be_unique_and_valid(client, admin):
    _create(client, admin)
    assert client.post("/api/service-clients", json={"name": "orders-service"}, headers=admin).status_code == 409
    assert client.post("/api/service-clients", json={"name": "x"}, headers=admin).status_code == 422
    assert client.post("/api/service-clients", json={"name": "ok name", "expires_in_days": 0}, headers=admin).status_code == 422


def test_expiry_on_create(client, admin):
    c = _create(client, admin, name="short lived", expires_in_days=30)
    exp = datetime.fromisoformat(c["expires_at"])
    assert timedelta(days=29) < exp - datetime.now(UTC) < timedelta(days=31)


def test_endpoints_need_permissions(client, admin):
    c = _create(client, admin)
    nobody = _user_with("nobody@example.com", ["orders:read"])
    assert client.get("/api/service-clients", headers=nobody).status_code == 403
    assert client.post("/api/service-clients", json={"name": "abc"}, headers=nobody).status_code == 403
    assert client.patch(f"/api/service-clients/{c['id']}", json={"is_active": False}, headers=nobody).status_code == 403
    assert client.post(f"/api/service-clients/{c['id']}/rotate-secret", headers=nobody).status_code == 403
    assert client.delete(f"/api/service-clients/{c['id']}", headers=nobody).status_code == 403
    assert client.get("/api/service-clients").status_code == 401
    reader = _user_with("reader@example.com", ["service_clients:read"])
    assert client.get("/api/service-clients", headers=reader).status_code == 200


def test_delete_and_audit_trail(client, admin):
    c = _create(client, admin)
    client.patch(f"/api/service-clients/{c['id']}", json={"name": "renamed svc"}, headers=admin)
    client.post(f"/api/service-clients/{c['id']}/rotate-secret", headers=admin)
    assert client.delete(f"/api/service-clients/{c['id']}", headers=admin).status_code == 200
    assert client.delete(f"/api/service-clients/{c['id']}", headers=admin).status_code == 404
    assert _token(client, c).status_code == 401          # deleted client is rejected, and that is audited
    items = _audit_items(client, admin)
    actions = [a["action"] for a in items if a["action"].startswith("service_client.")]
    assert sorted(actions) == sorted([
        "service_client.created", "service_client.updated", "service_client.secret_rotated",
        "service_client.deleted", "service_client.auth_failed",
    ])
    assert "rgs_" not in str(items)


def test_tokens_need_rs256(client, admin, monkeypatch):
    c = _create(client, admin)
    monkeypatch.setattr(settings, "ALGORITHM", "HS256")
    r = _token(client, c)
    assert r.status_code == 503 and r.json()["error"] == "server_error"


def test_service_token_verifies_with_the_published_key():
    claims = jwt.decode(
        security.create_access_token("svc_x", {"typ": "service"}, expires_minutes=5),
        keys.all_keys()[0].public_key,
        algorithms=["RS256"],
        audience=settings.JWT_AUDIENCE,
        issuer=settings.JWT_ISSUER,
    )
    assert claims["typ"] == "service"
