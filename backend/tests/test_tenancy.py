import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from app import keys, models, security, tenancy
from app.config import settings
from app.database import Base, SessionLocal, get_db
from app.deps import get_current_user
from app.tenancy import TenantMixin, scoped

PW = "Passw0rd123"


class Widget(TenantMixin, Base):  # a stand-in for "any table that belongs to one organization"
    __tablename__ = "widgets"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]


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


def _user(email, codes=()):
    """A user whose global role holds exactly `codes`. Returns the user id."""
    extra = {"email_verified": True} if hasattr(models.User, "email_verified") else {}
    with SessionLocal() as db:
        tenancy.ensure_org_roles(db)
        roles = [models.Role(name=f"role-{email}", permissions=[_perm(db, c) for c in codes])] if codes else []
        user = models.User(email=email, full_name=email.split("@")[0], hashed_password=security.hash_password(PW),
                           roles=roles, **extra)
        db.add(user)
        db.commit()
        return user.id


def _login(client, email):
    r = client.post("/api/auth/login", data={"username": email, "password": PW})
    assert r.status_code == 200, r.text
    return r.json()["access_token"], {"Authorization": f"Bearer {r.json()['access_token']}"}


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def _claims(token):
    return jwt.decode(token, options={"verify_signature": False})


def _make_org(client, creator, name="Acme Inc", **extra):
    _, h = _login(client, creator)
    r = client.post("/api/orgs", json={"name": name, **extra}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _join(org_id, email, role="org_member"):
    with SessionLocal() as db:
        uid = db.scalar(select(models.User.id).where(models.User.email == email))
        r = db.scalar(select(models.Role).where(models.Role.name == role))
        db.add(models.Membership(org_id=org_id, user_id=uid, role=r))
        db.commit()


def _role_of(org_id, email):
    with SessionLocal() as db:
        m = db.scalar(select(models.Membership).join(models.User).where(
            models.Membership.org_id == org_id, models.User.email == email))
        return m.role.name if m and m.role else None


CREATE = ["organizations:create"]


# ---------- seeding ----------------------------------------------------------------------------------
def test_org_roles_are_seeded_once():
    with SessionLocal() as db:
        tenancy.ensure_org_roles(db)
        tenancy.ensure_org_roles(db)
        db.commit()
        names = set(db.scalars(select(models.Role.name)))
        assert {"org_owner", "org_admin", "org_member"} <= names
        owner = db.scalar(select(models.Role).where(models.Role.name == "org_owner"))
        assert {p.code for p in owner.permissions} == set(tenancy.ORG_ROLES["org_owner"])
        assert db.scalar(select(models.Permission).where(models.Permission.code == "members:manage"))


# ---------- creating ---------------------------------------------------------------------------------
def test_creating_an_org_makes_you_the_owner(client):
    _user("ann@example.com", CREATE)
    org = _make_org(client, "ann@example.com")
    assert org["slug"] == "acme-inc" and org["member_count"] == 1
    assert _role_of(org["id"], "ann@example.com") == "org_owner"


def test_creating_needs_the_permission_and_a_unique_slug(client):
    _user("nobody@example.com")
    _, h = _login(client, "nobody@example.com")
    assert client.post("/api/orgs", json={"name": "Nope Co"}, headers=h).status_code == 403
    _user("ann@example.com", CREATE)
    _make_org(client, "ann@example.com")
    _, h = _login(client, "ann@example.com")
    assert client.post("/api/orgs", json={"name": "Acme Inc"}, headers=h).status_code == 409
    assert client.post("/api/orgs", json={"name": "Other", "slug": "ACME inc"}, headers=h).status_code == 409
    assert client.post("/api/orgs", json={"name": "x"}, headers=h).status_code == 422
    assert client.post("/api/orgs", json={"name": "!!!"}, headers=h).status_code == 422
    assert client.post("/api/orgs", json={"name": "Fine", "slug": "-"}, headers=h).status_code == 422


# ---------- the token carries the active organization -----------------------------------------------
def test_login_lands_in_your_oldest_org_and_the_token_says_so(client):
    _user("ann@example.com", ["dashboard:view", *CREATE])
    a = _make_org(client, "ann@example.com", "Alpha")
    _make_org(client, "ann@example.com", "Beta")
    token, h = _login(client, "ann@example.com")
    c = _claims(token)
    assert c["org_id"] == a["id"] and c["org_slug"] == "alpha"
    assert {"dashboard:view", "org:update", "members:manage"} <= set(c["perms"])  # global + org role
    mine = client.get("/api/orgs/mine", headers=h).json()
    assert [(o["slug"], o["current"], o["role"]) for o in mine] == [("alpha", True, "org_owner"), ("beta", False, "org_owner")]


def test_a_user_with_no_org_logs_in_as_before(client):
    _user("solo@example.com", ["dashboard:view"])
    token, h = _login(client, "solo@example.com")
    assert "org_id" not in _claims(token) and _claims(token)["perms"] == ["dashboard:view"]
    assert client.get("/api/orgs/mine", headers=h).json() == []
    me = client.get("/api/auth/me", headers=h).json()
    assert me["org"] is None and me["permissions"] == ["dashboard:view"]


def test_switching_gives_a_new_token_and_is_remembered(client):
    _user("ann@example.com", CREATE)
    _make_org(client, "ann@example.com", "Alpha")
    b = _make_org(client, "ann@example.com", "Beta")
    _, h = _login(client, "ann@example.com")
    r = client.post(f"/api/orgs/{b['id']}/switch", headers=h)
    assert r.status_code == 200 and r.json()["org"]["slug"] == "beta"
    new = r.json()["access_token"]
    assert _claims(new)["org_id"] == b["id"]
    assert client.get("/api/auth/me", headers=_h(new)).json()["org"]["id"] == b["id"]
    # a later login (or refresh) returns to the organization used last, not the oldest
    token, _ = _login(client, "ann@example.com")
    assert _claims(token)["org_id"] == b["id"]


def test_you_cannot_switch_into_an_org_you_are_not_in_or_a_disabled_one(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com", CREATE)
    a = _make_org(client, "ann@example.com", "Alpha")
    _, hb = _login(client, "bob@example.com")
    assert client.post(f"/api/orgs/{a['id']}/switch", headers=hb).status_code == 403
    assert client.post("/api/orgs/9999/switch", headers=hb).status_code == 404
    _user("mgr@example.com", ["organizations:manage"])
    _, hm = _login(client, "mgr@example.com")
    _, ha = _login(client, "ann@example.com")
    assert client.patch(f"/api/orgs/{a['id']}", json={"is_active": False}, headers=hm).status_code == 200
    assert client.post(f"/api/orgs/{a['id']}/switch", headers=ha).status_code == 403


# ---------- permissions are scoped to the organization ---------------------------------------------
def test_org_permissions_only_count_in_that_org(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com", ["dashboard:view"])
    a = _make_org(client, "ann@example.com", "Alpha")
    b = _make_org(client, "ann@example.com", "Beta")
    _join(a["id"], "bob@example.com", "org_admin")
    _join(b["id"], "bob@example.com", "org_member")
    _tok, hb = _login(client, "bob@example.com")  # oldest membership = Alpha
    assert "members:manage" in client.get("/api/auth/me", headers=hb).json()["permissions"]
    assert client.post(f"/api/orgs/{a['id']}/members", json={"email": "ann@example.com"}, headers=hb).status_code == 409
    assert client.post(f"/api/orgs/{b['id']}/members", json={"email": "ann@example.com"}, headers=hb).status_code == 403
    # after switching, the token and /me reflect the weaker role
    new = client.post(f"/api/orgs/{b['id']}/switch", headers=hb).json()["access_token"]
    perms = client.get("/api/auth/me", headers=_h(new)).json()["permissions"]
    assert "members:manage" not in perms and "members:read" in perms and "dashboard:view" in perms
    assert "members:manage" not in _claims(new)["perms"]


def test_owning_one_org_gives_nothing_in_another(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com", CREATE)
    _user("cat@example.com")
    _make_org(client, "ann@example.com", "Alpha")
    b = _make_org(client, "bob@example.com", "Beta")
    _, ha = _login(client, "ann@example.com")
    assert client.get(f"/api/orgs/{b['id']}/members", headers=ha).status_code == 403
    assert client.post(f"/api/orgs/{b['id']}/members", json={"email": "cat@example.com"}, headers=ha).status_code == 403
    assert client.patch(f"/api/orgs/{b['id']}", json={"name": "Hijack"}, headers=ha).status_code == 403
    assert client.delete(f"/api/orgs/{b['id']}", headers=ha).status_code == 403


def test_revoked_membership_stops_working_even_with_an_old_token(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com", ["dashboard:view"])
    a = _make_org(client, "ann@example.com")
    _join(a["id"], "bob@example.com", "org_admin")
    _tok, hb = _login(client, "bob@example.com")
    assert client.get(f"/api/orgs/{a['id']}/members", headers=hb).status_code == 200
    _, ha = _login(client, "ann@example.com")
    uid = next(m["user_id"] for m in client.get(f"/api/orgs/{a['id']}/members", headers=ha).json() if m["email"] == "bob@example.com")
    assert client.delete(f"/api/orgs/{a['id']}/members/{uid}", headers=ha).status_code == 200
    me = client.get("/api/auth/me", headers=hb).json()  # same old token
    assert me["org"] is None and me["permissions"] == ["dashboard:view"]
    assert client.get(f"/api/orgs/{a['id']}/members", headers=hb).status_code == 403


def test_disabling_an_org_drops_it_from_the_token(client):
    _user("ann@example.com", ["dashboard:view", *CREATE])
    _user("mgr@example.com", ["organizations:manage"])
    a = _make_org(client, "ann@example.com")
    _tok, ha = _login(client, "ann@example.com")
    _, hm = _login(client, "mgr@example.com")
    assert client.patch(f"/api/orgs/{a['id']}", json={"is_active": False}, headers=hm).status_code == 200
    assert client.get("/api/auth/me", headers=ha).json()["org"] is None
    assert client.get("/api/orgs/mine", headers=ha).json() == []
    # an owner cannot disable (or re-enable) the org; only platform managers can
    assert client.patch(f"/api/orgs/{a['id']}", json={"is_active": True}, headers=ha).status_code == 403


# ---------- members ---------------------------------------------------------------------------------------
def test_add_list_change_and_remove_members(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com")
    o = _make_org(client, "ann@example.com")
    _, h = _login(client, "ann@example.com")
    r = client.post(f"/api/orgs/{o['id']}/members", json={"email": " Bob@Example.com ", "role": "org_admin"}, headers=h)
    assert r.status_code == 201 and r.json()["role"] == "org_admin"
    uid = r.json()["user_id"]
    assert [m["email"] for m in client.get(f"/api/orgs/{o['id']}/members", headers=h).json()] == ["ann@example.com", "bob@example.com"]
    assert client.patch(f"/api/orgs/{o['id']}/members/{uid}", json={"role": "org_member"}, headers=h).json()["role"] == "org_member"
    assert client.delete(f"/api/orgs/{o['id']}/members/{uid}", headers=h).status_code == 200
    assert client.delete(f"/api/orgs/{o['id']}/members/{uid}", headers=h).status_code == 404


def test_member_input_is_validated(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com")
    o = _make_org(client, "ann@example.com")
    _, h = _login(client, "ann@example.com")
    url = f"/api/orgs/{o['id']}/members"
    assert client.post(url, json={"email": "ghost@example.com"}, headers=h).status_code == 404
    assert client.post(url, json={"email": "bob@example.com", "role": "admin"}, headers=h).status_code == 400  # a global role
    assert client.post(url, json={"email": "bob@example.com", "role": "nope"}, headers=h).status_code == 400
    assert client.post(url, json={"email": "bob@example.com"}, headers=h).status_code == 201
    assert client.post(url, json={"email": "bob@example.com"}, headers=h).status_code == 409
    assert client.get("/api/orgs/9999/members", headers=h).status_code == 404


def test_plain_members_can_read_but_not_manage(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com")
    _user("cat@example.com")
    o = _make_org(client, "ann@example.com")
    _join(o["id"], "bob@example.com", "org_member")
    _, hb = _login(client, "bob@example.com")
    assert client.get(f"/api/orgs/{o['id']}/members", headers=hb).status_code == 200
    assert client.post(f"/api/orgs/{o['id']}/members", json={"email": "cat@example.com"}, headers=hb).status_code == 403
    assert client.patch(f"/api/orgs/{o['id']}", json={"name": "Mine now"}, headers=hb).status_code == 403


def test_admins_cannot_touch_owners_or_make_new_ones(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com")
    _user("cat@example.com")
    o = _make_org(client, "ann@example.com")
    _join(o["id"], "bob@example.com", "org_admin")
    _join(o["id"], "cat@example.com", "org_member")
    _, hb = _login(client, "bob@example.com")
    uids = {m["email"]: m["user_id"] for m in client.get(f"/api/orgs/{o['id']}/members", headers=hb).json()}
    base = f"/api/orgs/{o['id']}/members"
    assert client.patch(f"{base}/{uids['cat@example.com']}", json={"role": "org_owner"}, headers=hb).status_code == 403
    assert client.patch(f"{base}/{uids['bob@example.com']}", json={"role": "org_owner"}, headers=hb).status_code == 403
    assert client.patch(f"{base}/{uids['ann@example.com']}", json={"role": "org_member"}, headers=hb).status_code == 403
    assert client.delete(f"{base}/{uids['ann@example.com']}", headers=hb).status_code == 403
    assert _role_of(o["id"], "ann@example.com") == "org_owner"
    _, ha = _login(client, "ann@example.com")
    assert client.patch(f"{base}/{uids['cat@example.com']}", json={"role": "org_owner"}, headers=ha).status_code == 200


def test_an_org_always_keeps_one_owner(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com")
    o = _make_org(client, "ann@example.com")
    _, ha = _login(client, "ann@example.com")
    me = client.get(f"/api/orgs/{o['id']}/members", headers=ha).json()[0]["user_id"]
    base = f"/api/orgs/{o['id']}/members"
    assert client.patch(f"{base}/{me}", json={"role": "org_admin"}, headers=ha).status_code == 409
    assert client.delete(f"{base}/{me}", headers=ha).status_code == 409  # leaving as the last owner
    client.post(base, json={"email": "bob@example.com", "role": "org_owner"}, headers=ha)
    assert client.patch(f"{base}/{me}", json={"role": "org_admin"}, headers=ha).status_code == 200


def test_anyone_can_leave_an_org(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com")
    o = _make_org(client, "ann@example.com")
    _join(o["id"], "bob@example.com", "org_member")
    tok, hb = _login(client, "bob@example.com")
    bob = _claims(tok)["sub"]
    assert client.delete(f"/api/orgs/{o['id']}/members/{bob}", headers=hb).status_code == 200
    assert _role_of(o["id"], "bob@example.com") is None


# ---------- platform managers, update, delete ------------------------------------------------------
def test_platform_manager_can_run_any_org(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com")
    _user("mgr@example.com", ["organizations:manage", "organizations:read"])
    o = _make_org(client, "ann@example.com")
    _, hm = _login(client, "mgr@example.com")
    assert client.get("/api/orgs", headers=hm).json()[0]["member_count"] == 1
    assert client.post(f"/api/orgs/{o['id']}/members", json={"email": "bob@example.com", "role": "org_owner"}, headers=hm).status_code == 201
    assert client.patch(f"/api/orgs/{o['id']}", json={"name": "Renamed"}, headers=hm).json()["name"] == "Renamed"
    assert client.delete(f"/api/orgs/{o['id']}", headers=hm).status_code == 200


def test_listing_all_orgs_is_platform_only(client):
    _user("ann@example.com", CREATE)
    _make_org(client, "ann@example.com")
    _, h = _login(client, "ann@example.com")
    assert client.get("/api/orgs", headers=h).status_code == 403


def test_only_owners_can_delete_and_it_cleans_up(client):
    _user("ann@example.com", CREATE)
    _user("bob@example.com")
    o = _make_org(client, "ann@example.com")
    _join(o["id"], "bob@example.com", "org_admin")
    _, hb = _login(client, "bob@example.com")
    assert client.patch(f"/api/orgs/{o['id']}", json={"name": "Bob Co"}, headers=hb).status_code == 200  # admins may rename
    assert client.delete(f"/api/orgs/{o['id']}", headers=hb).status_code == 403
    _, ha = _login(client, "ann@example.com")
    assert client.delete(f"/api/orgs/{o['id']}", headers=ha).status_code == 200
    with SessionLocal() as db:
        assert db.scalar(select(models.Membership)) is None
        assert db.scalar(select(models.User).where(models.User.email == "bob@example.com")) is not None
    assert client.get("/api/auth/me", headers=ha).json()["org"] is None  # her token still names a deleted org


def test_deleting_an_org_clears_last_org_id(client):
    _user("ann@example.com", CREATE)
    o = _make_org(client, "ann@example.com")
    _, h = _login(client, "ann@example.com")
    client.post(f"/api/orgs/{o['id']}/switch", headers=h)
    client.delete(f"/api/orgs/{o['id']}", headers=h)
    with SessionLocal() as db:
        assert db.scalar(select(models.User.last_org_id).where(models.User.email == "ann@example.com")) is None


# ---------- audit ---------------------------------------------------------------------------------------
def test_org_changes_are_audited(client):
    _user("ann@example.com", ["audit:read", *CREATE])
    _user("bob@example.com")
    o = _make_org(client, "ann@example.com")
    _, h = _login(client, "ann@example.com")
    uid = client.post(f"/api/orgs/{o['id']}/members", json={"email": "bob@example.com"}, headers=h).json()["user_id"]
    client.patch(f"/api/orgs/{o['id']}/members/{uid}", json={"role": "org_admin"}, headers=h)
    client.delete(f"/api/orgs/{o['id']}/members/{uid}", headers=h)
    client.patch(f"/api/orgs/{o['id']}", json={"name": "New Name"}, headers=h)
    client.delete(f"/api/orgs/{o['id']}", headers=h)
    r = client.get("/api/audit-logs", headers=h)
    body = r.json()
    items = body["items"] if isinstance(body, dict) else body
    got = [a["action"] for a in items if a["action"].startswith("org.")]
    assert sorted(got) == sorted(["org.created", "org.member_added", "org.member_role_changed",
                                  "org.member_removed", "org.updated", "org.deleted"])


# ---------- building tenant-scoped features on top -------------------------------------------------------
def test_scoped_only_returns_the_active_orgs_rows(client):
    _user("ann@example.com", CREATE)
    a = _make_org(client, "ann@example.com", "Alpha")
    b = _make_org(client, "ann@example.com", "Beta")
    with SessionLocal() as db:
        db.add_all([Widget(org_id=a["id"], name="a1"), Widget(org_id=a["id"], name="a2"), Widget(org_id=b["id"], name="b1")])
        db.commit()
        org_b = db.get(models.Organization, b["id"])
        assert [w.name for w in db.scalars(scoped(select(Widget), Widget, org_b))] == ["b1"]


def test_get_current_org_dependency(client):
    _user("ann@example.com", CREATE)
    _user("solo@example.com")
    _make_org(client, "ann@example.com", "Alpha")
    mini = FastAPI()
    get_current_org = tenancy.get_current_org_factory(get_current_user, get_db)

    @mini.get("/whoami")
    def whoami(org=Depends(get_current_org)):
        return {"org": org.slug}

    c = TestClient(mini)
    _, ha = _login(client, "ann@example.com")
    assert c.get("/whoami", headers=ha).json() == {"org": "alpha"}
    _, hs = _login(client, "solo@example.com")
    r = c.get("/whoami", headers=hs)
    assert r.status_code == 400 and "organization" in r.json()["detail"].lower()


def test_service_tokens_still_do_not_work_as_users(client):
    from app.security import create_access_token
    tok = create_access_token("svc_x", {"typ": "service", "org_id": 1})
    assert client.get("/api/auth/me", headers=_h(tok)).status_code == 401
