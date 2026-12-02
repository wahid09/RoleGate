import os
import sys
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization

from app import keys
from app.config import settings
from app.security import create_access_token


@pytest.fixture(autouse=True)
def rs256(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "ALGORITHM", "RS256")
    monkeypatch.setattr(settings, "JWT_KEY_DIR", str(tmp_path / "keys"))
    keys.reset_cache()
    yield
    keys.reset_cache()


def _public_key(jwk):
    return jwt.algorithms.RSAAlgorithm.from_jwk(jwk)


def test_jwks_publishes_public_keys_only(client):
    body = client.get("/.well-known/jwks.json").json()
    assert len(body["keys"]) == 1
    jwk = body["keys"][0]
    assert jwk["kty"] == "RSA" and jwk["alg"] == "RS256" and jwk["use"] == "sig" and jwk["kid"]
    assert not set(jwk) & {"d", "p", "q", "dp", "dq", "qi"}


def test_login_token_verifies_with_published_key(client, make_user):
    headers = make_user("ada@example.com")
    token = headers["Authorization"].split()[1]
    jwk = client.get("/.well-known/jwks.json").json()["keys"][0]
    assert jwt.get_unverified_header(token)["kid"] == jwk["kid"]
    claims = jwt.decode(token, _public_key(jwk), algorithms=["RS256"], audience=settings.JWT_AUDIENCE, issuer=settings.JWT_ISSUER)
    assert claims["email"] == "ada@example.com"
    assert claims["roles"] == ["user"]
    assert isinstance(claims["perms"], list)


def test_api_accepts_rs256_tokens(client, make_user):
    headers = make_user("ada@example.com")
    assert client.get("/api/auth/me", headers=headers).status_code == 200

@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes do not exist on Windows")
def test_key_is_persisted_and_private(client):
    first = client.get("/.well-known/jwks.json").json()["keys"][0]["kid"]
    keys.reset_cache()
    assert client.get("/.well-known/jwks.json").json()["keys"][0]["kid"] == first
    (path,) = [p for p in os.scandir(settings.JWT_KEY_DIR) if p.name.endswith(".pem")]
    assert os.stat(path).st_mode & 0o077 == 0


@pytest.mark.parametrize("kind", ["wrong_key", "none", "hs256", "wrong_audience", "wrong_issuer", "no_kid"])
def test_forged_or_mismatched_tokens_are_rejected(client, make_user, kind):
    make_user("ada@example.com")
    now = int(time.time())
    claims = {"sub": "1", "iat": now, "exp": now + 600, "iss": settings.JWT_ISSUER, "aud": settings.JWT_AUDIENCE}
    if kind == "wrong_key":
        from cryptography.hazmat.primitives.asymmetric import rsa

        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = other.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        token = jwt.encode(claims, pem, algorithm="RS256", headers={"kid": keys.all_keys()[0].kid})
    elif kind == "none":
        token = jwt.encode(claims, None, algorithm="none", headers={"kid": keys.all_keys()[0].kid})
    elif kind == "hs256":
        token = jwt.encode(claims, settings.SECRET_KEY, algorithm="HS256", headers={"kid": keys.all_keys()[0].kid})
    elif kind == "wrong_audience":
        token = keys.sign({**claims, "aud": "someone-else"})
    elif kind == "wrong_issuer":
        token = keys.sign({**claims, "iss": "evil"})
    else:
        token = jwt.encode(claims, keys.all_keys()[0].private_pem, algorithm="RS256")
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_expired_token_is_rejected(client, make_user):
    make_user("ada@example.com")
    now = int(time.time())
    token = keys.sign({"sub": "1", "iat": now - 1000, "exp": now - 10, "iss": settings.JWT_ISSUER, "aud": settings.JWT_AUDIENCE})
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_rotation_keeps_old_tokens_valid_until_pruned(client, make_user):
    headers = make_user("ada@example.com")
    old_kid = keys.all_keys()[0].kid
    new_kid = keys.rotate().kid
    assert new_kid != old_kid
    published = [k["kid"] for k in client.get("/.well-known/jwks.json").json()["keys"]]
    assert set(published) == {old_kid, new_kid}
    assert client.get("/api/auth/me", headers=headers).status_code == 200  # token signed by the old key
    fresh = create_access_token("1")
    assert jwt.get_unverified_header(fresh)["kid"] == new_kid

    assert keys.prune() == []  # too soon
    future = time.time() + settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60 + keys.GRACE_SECONDS + 5
    assert keys.prune(now=future) == [old_kid]
    assert [k["kid"] for k in client.get("/.well-known/jwks.json").json()["keys"]] == [new_kid]
    assert client.get("/api/auth/me", headers=headers).status_code == 401


def test_jwks_is_empty_in_hs256_mode(client, monkeypatch):
    monkeypatch.setattr(settings, "ALGORITHM", "HS256")
    assert client.get("/.well-known/jwks.json").json() == {"keys": []}
