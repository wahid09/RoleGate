from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class ServiceAuthError(Exception):
    """RoleGate refused the service credentials, or could not be reached."""


class ServiceTokenSource:
    """Gets (and caches) an access token for *this* service, using the client-credentials grant.

        source = ServiceTokenSource("http://backend:8000/api/oauth/token", client_id, client_secret)
        httpx.get("http://orders:8000/orders", headers=source.headers())

    The token is reused until shortly before it expires, then renewed. Safe to share between threads.
    """

    def __init__(
        self,
        token_url: str,
        client_id: str,
        client_secret: str,
        *,
        scope: str | None = None,
        refresh_margin: int = 30,
        timeout: int = 5,
    ):
        self.token_url = token_url
        self._form = {"grant_type": "client_credentials", "client_id": client_id, "client_secret": client_secret}
        if scope:
            self._form["scope"] = scope
        self._margin = refresh_margin
        self._timeout = timeout
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = threading.Lock()

    def token(self) -> str:
        with self._lock:
            if self._token is None or time.monotonic() >= self._expires_at - self._margin:
                self._fetch()
            return self._token  # type: ignore[return-value]

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token()}"}

    def invalidate(self) -> None:
        """Forget the cached token, for example after a 401 from the service you called."""
        with self._lock:
            self._token = None

    def _fetch(self) -> None:
        request = urllib.request.Request(
            self.token_url, data=urllib.parse.urlencode(self._form).encode(), method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                body = json.load(response)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = json.load(exc).get("error", "")
            except (ValueError, OSError):
                pass
            raise ServiceAuthError(f"RoleGate refused the credentials ({exc.code} {detail})".strip()) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ServiceAuthError(f"Cannot reach RoleGate: {exc}") from exc
        try:
            self._token = body["access_token"]
            self._expires_at = time.monotonic() + float(body.get("expires_in", 300))
        except (KeyError, TypeError, ValueError) as exc:
            raise ServiceAuthError("Unexpected response from RoleGate") from exc
