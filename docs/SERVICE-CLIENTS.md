# Service clients (service-to-service access)

Other services need their own identity to call your APIs: not a user's login, and not a shared password.
RoleGate gives each service a **service client**: a client ID, a secret and a list of permissions. The service
exchanges its secret for a short-lived access token (OAuth2 *client-credentials* grant) and sends that token as
`Authorization: Bearer ...`. Receiving services verify it exactly like a user token (see
[TOKEN-VERIFICATION.md](TOKEN-VERIFICATION.md)).

```
orders-service ──client_id + secret──► RoleGate  POST /api/oauth/token
orders-service ◄── access token (10 min, perms: orders:read, ...) ──
orders-service ──Bearer token──► billing-service  (checks signature + permission via the public keys)
```

Requires `ALGORITHM=RS256` (step 1). With HS256 the token endpoint answers 503.

## 1. Create a client (Dev Console > Service clients)

- **Name** the service that will use it.
- **Permissions** are ordinary permission codes (`orders:read`). You can only grant permissions you hold yourself.
- **Expiry** is optional; use it for temporary integrations.
- The **secret is shown once**. Only its SHA-256 hash is stored, so it cannot be recovered; rotate it if lost.

Needs `service_clients:create` (and `read`, `update`, `delete` for the other actions).

## 2. Use it from the calling service

```python
from rolegate_client import ServiceTokenSource

rolegate = ServiceTokenSource(
    "http://backend:8000/api/oauth/token",
    client_id="svc_...", client_secret="rgs_...",   # from environment variables, never from code
)

httpx.get("http://billing:8000/invoices", headers=rolegate.headers())
```

The token is cached and renewed shortly before it expires; one request is shared between threads. Call
`rolegate.invalidate()` after a 401 to force a new token. Without Python:

```powershell
curl.exe -s -X POST http://localhost/api/oauth/token -d "grant_type=client_credentials" -d "client_id=svc_..." -d "client_secret=rgs_..."
```

Optional `scope=orders:read` asks for fewer permissions than the client has; asking for more returns `invalid_scope`.
HTTP Basic auth (`client_id:client_secret`) also works.

## 3. Protect the receiving service

```python
auth = RoleGateAuth(TokenVerifier("http://backend:8000/.well-known/jwks.json"))

@app.get("/invoices")
def invoices(caller: Principal = Depends(auth.require("invoices:read"))):
    who = caller.subject          # "svc_..." for a service, the user id for a person
    if caller.is_service: ...
```

Users and services use the same `require(...)`. `caller.is_service` and `caller.client_id` tell them apart.

## Rules and behaviour

| Topic | Behaviour |
| --- | --- |
| Token lifetime | `SERVICE_TOKEN_EXPIRE_MINUTES` (default 10). No refresh tokens: the service asks again |
| Token claims | `sub` and `client_id` = client ID, `typ: "service"`, `perms`, `scope`, `iss`, `aud` |
| RoleGate's own user API | Service tokens are **rejected** there; they are for other services |
| Disable / delete / expire | No new tokens. Tokens already issued work until they expire (at most 10 minutes) |
| Rotate secret | The old secret stops working immediately; the new one is shown once |
| Deleting a permission | Disappears from new tokens automatically |
| Privilege escalation | You cannot grant permissions you do not hold. When editing, scopes a client already has may stay even if you do not hold them (shown locked) |
| Failed sign-ins | Audited as `service_client.auth_failed` with the reason (unknown client, bad secret, disabled, expired); the secret is never logged |
| Rate limit | `/api/oauth/token` is limited per IP (60 per minute) |
| Audit | `service_client.created / updated / secret_rotated / deleted` |
| Timing | Unknown client IDs take the same time as a wrong secret |

## Good practice

- One client per service, with the fewest permissions it needs.
- Keep secrets in environment variables or a secret manager, never in git.
- Set an expiry on temporary clients and rotate secrets on a schedule.
- Watch `service_client.auth_failed` in the audit log (and add a Grafana alert if you like).

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `503 server_error` from `/api/oauth/token` | Backend still on HS256; set `ALGORITHM=RS256` |
| `401 invalid_client` | Wrong ID or secret, or the client is disabled or expired (same answer on purpose) |
| `400 invalid_scope` | The requested scope is not granted to this client |
| Token works but the receiving service says 403 | The client lacks that permission; edit the client |
| New permission missing from tokens | It must exist in Permissions and be granted to the client |
| 500 on RoleGate's own API with a service token | `deps.py` check for `typ == "service"` is missing (step 4 above) |
