# rolegate-client

Lets any Python service trust RoleGate-issued access tokens. It only needs RoleGate's public keys, never a shared secret.

    pip install "rolegate-client[fastapi] @ git+https://github.com/wahid09/RoleGate.git#subdirectory=rolegate-client"

## FastAPI

```python
from fastapi import Depends, FastAPI
from rolegate_client import Principal, RoleGateAuth, TokenVerifier

auth = RoleGateAuth(TokenVerifier(
    "http://backend:8000/.well-known/jwks.json",   # RoleGate's key endpoint
    audience="rolegate-services",                   # must match JWT_AUDIENCE
    issuer="rolegate",                              # must match JWT_ISSUER
))
app = FastAPI()

@app.get("/orders")
def list_orders(user: Principal = Depends(auth.require("orders:read"))):
    return {"for": user.email}

@app.delete("/orders/{id}")
def delete_order(id: int, user: Principal = Depends(auth.require_any("orders:delete", "orders:admin"))): ...
```

| Helper | Allows the request when |
| --- | --- |
| `auth.current_user` | the token is valid |
| `auth.require("a", "b")` | the caller has all listed permissions |
| `auth.require_any("a", "b")` | the caller has at least one |
| `auth.require_role("admin")` | the caller has one of the listed roles |

Responses: 401 for a missing or invalid token, 403 for a missing permission, 503 when RoleGate's keys cannot be fetched.

## Without FastAPI

```python
principal = TokenVerifier(jwks_url).verify(token)   # raises TokenError / JwksUnavailable
principal.user_id, principal.email, principal.roles, principal.permissions
```

## What is checked
RS256 signature (against the key named by `kid`), `exp`, `iss`, `aud`, required claims. `none` and HS256 tokens are rejected.
Keys are cached for 5 minutes and refetched when a new `kid` appears, at most once per 30 seconds.


## Organizations (multi-tenancy), since 0.3.0

When the caller is acting inside an organization, the token carries `org_id` and `org_slug`, and `perms`
already includes what their role in that organization allows. `Principal` exposes them:

```python
@app.get("/orders")
def list_orders(user: Principal = Depends(auth.require_org("orders:read"))):
    return db.query(Order).filter(Order.org_id == user.org_id).all()   # always filter by tenant
```

`require_org()` returns 400 when no organization is active, 403 when a listed permission is missing.
Store `org_id` on every tenant-owned row and filter by it in one place. Service tokens (client credentials)
have no organization.
