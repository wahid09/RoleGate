from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

import jwt
from jwt import PyJWKClient
from jwt.exceptions import PyJWKClientConnectionError, PyJWKClientError


class TokenError(Exception):
    """The token is missing, malformed, expired, or not meant for this service."""


class JwksUnavailable(Exception):
    """RoleGate's public keys could not be fetched, so the token could not be checked."""


@dataclass(frozen=True)
class Principal:
    """Who is calling, as stated by a verified RoleGate access token."""

    user_id: int | None
    email: str
    roles: tuple[str, ...] = ()
    permissions: frozenset[str] = field(default_factory=frozenset)
    claims: dict = field(default_factory=dict, compare=False, repr=False)
    client_id: str | None = None  # set for service tokens (another service calling you)
    org_id: int | None = None  # the organization (tenant) the caller is acting in, if any
    org_slug: str | None = None

    @property
    def is_service(self) -> bool:
        return self.client_id is not None

    @property
    def subject(self) -> str:
        """A stable identifier for logs: the user id, or the service client id."""
        return self.client_id if self.is_service else str(self.user_id)

    def has(self, *codes: str) -> bool:
        return all(c in self.permissions for c in codes)

    def has_any(self, *codes: str) -> bool:
        return any(c in self.permissions for c in codes)


class TokenVerifier:
    """Checks RoleGate access tokens against its published public keys (JWKS).

    Keys are cached, and refetched automatically when a token names a key id we have not seen,
    so key rotation needs no restart.
    """

    def __init__(
        self,
        jwks_url: str | None = None,
        *,
        audience: str = "rolegate-services",
        issuer: str = "rolegate",
        cache_seconds: int = 300,
        leeway: int = 10,
        timeout: int = 5,
        min_refresh_seconds: int = 30,
        jwk_client=None,
    ):
        if jwk_client is None:
            if not jwks_url:
                raise ValueError("jwks_url is required")
            jwk_client = PyJWKClient(jwks_url, cache_keys=True, lifespan=cache_seconds, timeout=timeout)
        self._jwks = jwk_client
        self.audience = audience
        self.issuer = issuer
        self.leeway = leeway
        self._min_refresh = min_refresh_seconds
        self._last_refresh = float('-inf')
        self._refresh_lock = threading.Lock()

    def _signing_key(self, token: str):
        try:
            return self._jwks.get_signing_key_from_jwt(token)
        except PyJWKClientConnectionError:
            raise
        except PyJWKClientError:
            # Unknown key id: RoleGate may have rotated keys. Refetch, but at most once per
            # min_refresh_seconds so forged key ids cannot make us hammer the auth service.
            refresh = getattr(self._jwks, "get_jwk_set", None)
            with self._refresh_lock:
                if refresh is None or time.monotonic() - self._last_refresh < self._min_refresh:
                    raise
                self._last_refresh = time.monotonic()
                refresh(refresh=True)
            return self._jwks.get_signing_key_from_jwt(token)

    def verify(self, token: str) -> Principal:
        if not token:
            raise TokenError("missing token")
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256":
                raise TokenError("unexpected algorithm")
            signing_key = self._signing_key(token)
        except PyJWKClientConnectionError as exc:
            raise JwksUnavailable(str(exc)) from exc
        except (PyJWKClientError, jwt.PyJWTError) as exc:
            raise TokenError(str(exc)) from exc

        try:
            claims = jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway,
                options={"require": ["exp", "iat", "sub", "aud", "iss"]},
            )
            service = claims.get("typ") == "service"
            user_id = None if service else int(claims["sub"])
        except (jwt.PyJWTError, ValueError) as exc:
            raise TokenError(str(exc)) from exc

        org_id = claims.get("org_id")
        if isinstance(org_id, bool) or not isinstance(org_id, int):
            org_id = None  # a malformed claim means "no organization", never a guess
        org_slug = claims.get("org_slug")

        return Principal(
            user_id=user_id,
            email=claims.get("email", ""),
            roles=tuple(claims.get("roles", ())),
            permissions=frozenset(claims.get("perms", ())),
            claims=claims,
            client_id=str(claims["sub"]) if service else None,
            org_id=org_id,
            org_slug=org_slug if isinstance(org_slug, str) else None,
        )
