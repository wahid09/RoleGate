import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from jwt.exceptions import PyJWKClientConnectionError
from rolegate_client import (
    JwksUnavailable,
    Principal,
    RoleGateAuth,
    TokenError,
    TokenVerifier,
)

ISS, AUD = "rolegate", "rolegate-services"


def make_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk_for(private, kid):
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    return {**jwk, "kid": kid, "use": "sig", "alg": "RS256"}


def token(private, kid="k1", **over):
    now = int(time.time())
    claims = {"sub": "7", "iat": now, "exp": now + 600, "iss": ISS, "aud": AUD,
              "email": "ada@example.com", "roles": ["manager"], "perms": ["orders:read", "orders:update"], **over}
    return jwt.encode(claims, private, algorithm="RS256", headers={"kid": kid})


class FakeJwks:
    def __init__(self, public_key=None, error=None):
        self.public_key, self.error = public_key, error

    def get_signing_key_from_jwt(self, _):
        if self.error:
            raise self.error
        return type("K", (), {"key": self.public_key})()


@pytest.fixture
def key():
    return make_key()


@pytest.fixture
def verifier(key):
    return TokenVerifier(jwk_client=FakeJwks(key.public_key()))


def test_valid_token_becomes_a_principal(verifier, key):
    p = verifier.verify(token(key))
    assert p == Principal(7, "ada@example.com", ("manager",), frozenset({"orders:read", "orders:update"}))
    assert p.has("orders:read") and not p.has("orders:delete") and p.has_any("x", "orders:update")


@pytest.mark.parametrize("over", [{"aud": "other"}, {"iss": "evil"}, {"exp": int(time.time()) - 100}, {"sub": "abc"}])
def test_bad_claims_are_rejected(verifier, key, over):
    with pytest.raises(TokenError):
        verifier.verify(token(key, **over))


def test_wrong_signature_and_unsigned_tokens_are_rejected(verifier):
    with pytest.raises(TokenError):
        verifier.verify(token(make_key()))
    now = int(time.time())
    unsigned = jwt.encode({"sub": "1", "iat": now, "exp": now + 60, "iss": ISS, "aud": AUD}, None, algorithm="none")
    with pytest.raises(TokenError):
        verifier.verify(unsigned)
    with pytest.raises(TokenError):
        verifier.verify("not-a-jwt")
    with pytest.raises(TokenError):
        verifier.verify("")


def test_hs256_token_is_rejected(verifier):
    now = int(time.time())
    forged = jwt.encode({"sub": "1", "iat": now, "exp": now + 60, "iss": ISS, "aud": AUD}, "secret" * 8, algorithm="HS256")
    with pytest.raises(TokenError):
        verifier.verify(forged)


def test_unreachable_jwks_is_not_reported_as_a_bad_token(key):
    v = TokenVerifier(jwk_client=FakeJwks(error=PyJWKClientConnectionError("down")))
    with pytest.raises(JwksUnavailable):
        v.verify(token(key))


def make_app(verifier):
    auth = RoleGateAuth(verifier)
    app = FastAPI()

    @app.get("/me")
    def me(user: Principal = Depends(auth.current_user)):
        return {"id": user.user_id}

    @app.get("/read")
    def read(user: Principal = Depends(auth.require("orders:read"))):
        return "ok"

    @app.get("/delete")
    def delete(user: Principal = Depends(auth.require("orders:delete"))):
        return "ok"

    @app.get("/any")
    def any_of(user: Principal = Depends(auth.require_any("orders:delete", "orders:update"))):
        return "ok"

    @app.get("/manager")
    def manager(user: Principal = Depends(auth.require_role("manager"))):
        return "ok"

    @app.get("/admin")
    def admin(user: Principal = Depends(auth.require_role("admin"))):
        return "ok"

    return TestClient(app)


def test_fastapi_dependencies(verifier, key):
    c = make_app(verifier)
    h = {"Authorization": f"Bearer {token(key)}"}
    assert c.get("/me").status_code == 401
    assert c.get("/me", headers={"Authorization": "Bearer junk"}).status_code == 401
    assert c.get("/me", headers=h).json() == {"id": 7}
    assert c.get("/read", headers=h).status_code == 200
    assert c.get("/delete", headers=h).status_code == 403
    assert c.get("/any", headers=h).status_code == 200
    assert c.get("/manager", headers=h).status_code == 200
    assert c.get("/admin", headers=h).status_code == 403


def test_fastapi_returns_503_when_keys_unavailable(key):
    c = make_app(TokenVerifier(jwk_client=FakeJwks(error=PyJWKClientConnectionError("down"))))
    assert c.get("/me", headers={"Authorization": f"Bearer {token(key)}"}).status_code == 503


class JwksServer:
    """A throwaway HTTP server standing in for RoleGate's /.well-known/jwks.json."""

    def __init__(self):
        self.keys = []
        self.hits = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits += 1
                body = json.dumps({"keys": outer.keys}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/.well-known/jwks.json"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


def test_real_jwks_fetch_and_key_rotation_without_restart():
    server = JwksServer()
    try:
        old, new = make_key(), make_key()
        server.keys = [jwk_for(old, "old")]
        v = TokenVerifier(server.url)
        assert v.verify(token(old, "old")).user_id == 7
        # RoleGate rotates: a new key signs, the old one is still published
        server.keys = [jwk_for(new, "new"), jwk_for(old, "old")]
        assert v.verify(token(new, "new")).user_id == 7
        assert v.verify(token(old, "old")).user_id == 7
        with pytest.raises(TokenError):
            v.verify(token(make_key(), "unknown"))
    finally:
        server.close()


def test_unreachable_server_raises_unavailable(key):
    v = TokenVerifier("http://127.0.0.1:9/.well-known/jwks.json", timeout=1)
    with pytest.raises(JwksUnavailable):
        v.verify(token(key))


def test_unknown_key_ids_cannot_trigger_a_refetch_storm():
    server = JwksServer()
    try:
        key = make_key()
        server.keys = [jwk_for(key, "k1")]
        v = TokenVerifier(server.url)
        v.verify(token(key, "k1"))
        for i in range(5):
            with pytest.raises(TokenError):
                v.verify(token(make_key(), f"forged{i}"))
        assert server.hits <= 3  # first fetch, one allowed refresh, nothing more
    finally:
        server.close()
