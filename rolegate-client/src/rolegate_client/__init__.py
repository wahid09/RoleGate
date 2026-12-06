from .service import ServiceAuthError, ServiceTokenSource
from .verifier import JwksUnavailable, Principal, TokenError, TokenVerifier

__all__ = [
    "JwksUnavailable",
    "Principal",
    "RoleGateAuth",
    "ServiceAuthError",
    "ServiceTokenSource",
    "TokenError",
    "TokenVerifier",
]


def __getattr__(name):  # FastAPI is optional, so only import it when asked for
    if name == "RoleGateAuth":
        from .fastapi import RoleGateAuth

        return RoleGateAuth
    raise AttributeError(name)
