from __future__ import annotations

from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer

from .verifier import JwksUnavailable, Principal, TokenError, TokenVerifier


class RoleGateAuth:
    """FastAPI dependencies for services that trust RoleGate.

        auth = RoleGateAuth(TokenVerifier("http://rolegate-backend:8000/.well-known/jwks.json"))

        @app.get("/orders")
        def orders(user: Principal = Depends(auth.require("orders:read"))): ...
    """

    def __init__(self, verifier: TokenVerifier, *, token_url: str = "/api/auth/login"):
        self.verifier = verifier
        oauth2 = OAuth2PasswordBearer(tokenUrl=token_url, auto_error=False)

        def current_user(token: str | None = Depends(oauth2)) -> Principal:
            if not token:
                raise HTTPException(401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
            try:
                return self.verifier.verify(token)
            except TokenError:
                raise HTTPException(401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"}) from None
            except JwksUnavailable:
                raise HTTPException(503, "Cannot verify credentials right now") from None

        self.current_user = current_user

    def require(self, *codes: str):
        """The caller must hold every listed permission."""

        def checker(user: Principal = Depends(self.current_user)) -> Principal:
            if not user.has(*codes):
                raise HTTPException(403, "Missing permission")
            return user

        return checker

    def require_any(self, *codes: str):
        """The caller must hold at least one of the listed permissions."""

        def checker(user: Principal = Depends(self.current_user)) -> Principal:
            if not user.has_any(*codes):
                raise HTTPException(403, "Missing permission")
            return user

        return checker

    def require_role(self, *names: str):
        def checker(user: Principal = Depends(self.current_user)) -> Principal:
            if not set(names) & set(user.roles):
                raise HTTPException(403, "Missing role")
            return user

        return checker
