import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

import pytest
from rolegate_client import ServiceAuthError, ServiceTokenSource


class FakeRoleGate:
    def __init__(self, expires_in=300, status=200):
        self.calls, self.forms = 0, []
        self.expires_in, self.status = expires_in, status
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                outer.calls += 1
                outer.forms.append(form)
                body = (
                    {"access_token": f"tok{outer.calls}", "token_type": "bearer", "expires_in": outer.expires_in}
                    if outer.status == 200
                    else {"error": "invalid_client"}
                )
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *a):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/api/oauth/token"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def server():
    s = FakeRoleGate()
    yield s
    s.close()


def test_sends_client_credentials_and_caches_the_token(server):
    src = ServiceTokenSource(server.url, "svc_1", "rgs_secret", scope="orders:read")
    assert src.token() == "tok1" and src.token() == "tok1"
    assert server.calls == 1
    assert server.forms[0] == {"grant_type": "client_credentials", "client_id": "svc_1",
                               "client_secret": "rgs_secret", "scope": "orders:read"}
    assert src.headers() == {"Authorization": "Bearer tok1"}


def test_renews_shortly_before_expiry():
    s = FakeRoleGate(expires_in=40)
    try:
        src = ServiceTokenSource(s.url, "svc_1", "x", refresh_margin=30)
        src.token()
        time.sleep(0.01)
        assert src.token() == "tok1"  # 40s lifetime, 30s margin: still fresh
        src._expires_at = time.monotonic() + 10  # pretend time passed
        assert src.token() == "tok2"
    finally:
        s.close()


def test_invalidate_forces_a_new_token(server):
    src = ServiceTokenSource(server.url, "svc_1", "x")
    src.token()
    src.invalidate()
    assert src.token() == "tok2"


def test_concurrent_callers_share_one_request(server):
    src = ServiceTokenSource(server.url, "svc_1", "x")
    results = []
    threads = [threading.Thread(target=lambda: results.append(src.token())) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert set(results) == {"tok1"} and server.calls == 1


def test_refused_credentials_raise_a_clear_error():
    s = FakeRoleGate(status=401)
    try:
        with pytest.raises(ServiceAuthError, match="401 invalid_client"):
            ServiceTokenSource(s.url, "svc_1", "bad").token()
    finally:
        s.close()


def test_unreachable_server_raises():
    with pytest.raises(ServiceAuthError, match="Cannot reach"):
        ServiceTokenSource("http://127.0.0.1:9/api/oauth/token", "a", "b", timeout=1).token()
