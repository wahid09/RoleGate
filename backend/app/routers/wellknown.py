from fastapi import APIRouter, Response

from .. import keys
from ..config import settings

router = APIRouter(tags=["well-known"])


@router.get("/.well-known/jwks.json")
def jwks(response: Response):
    """Public keys other services use to verify access tokens. Empty while tokens are signed with HS256."""
    response.headers["Cache-Control"] = "public, max-age=300"
    return keys.jwks() if settings.ALGORITHM == keys.ALG else {"keys": []}
