from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
ACCESS = "unique-test-access-abcdefghijklmnopqrstuvwxyz"
REFRESH = "unique-test-refresh-abcdefghijklmnopqrstuvwxyz"
PASSWORD = "unique-test-only-password"
SCRIPTS = ("test-login-flow-smoke.py", "test-session-cookie-flags-smoke.py")


@pytest.fixture()
def manager():
    class Handler(BaseHTTPRequestHandler):
        calls = []
        mode = "valid"

        def log_message(self, *args):
            pass

        def do_POST(self):  # noqa: N802
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            scope, method = self.path.rsplit("/", 1)
            self.calls.append(method)
            status = 200
            if method == "login":
                if self.mode == "denied" or data.get("password") != PASSWORD:
                    status = 401
                doc = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 900}
                if self.mode == "expired":
                    doc["expires_in"] = -1
                top = f"beagle_refresh_token={REFRESH}"
                if self.mode == "bad-scope":
                    scope = "/api/v1/auth"
                age = 604800
            else:
                status = 200 if data.get("refresh_token") == REFRESH else 400
                doc = {"ok": True, "revoked": True}
                top, age = "beagle_refresh_token=", (604800 if self.mode == "not-cleared" else 0)
            if self.mode == "insecure" and method == "login":
                flags = "X-Insecure=Secure; Other=HttpOnly"
            else:
                flags = "HttpOnly; Secure"
            self.send_response(status)
            self.send_header("Set-Cookie", f"{top}; Path={scope}; {flags}; SameSite=Strict; Max-Age={age}")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(json.dumps(doc).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        worker.start()
        try:
            yield Handler, f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            worker.join(timeout=3)


def run(script, base):
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / script), "--base", base],
        capture_output=True, text=True, timeout=12,
        env={**os.environ, "BEAGLE_SMOKE_PASSWORD": PASSWORD, "BEAGLE_MANAGER_API_TOKEN": PASSWORD},
    )
    for forbidden in (ACCESS[:15], REFRESH[:15], PASSWORD):
        assert forbidden not in result.stdout + result.stderr
    return result


@pytest.mark.parametrize("script", SCRIPTS)
@pytest.mark.parametrize("prefix", ("", "/beagle-api"))
def test_smoke_checks_the_browser_path_and_revokes_its_session(manager, script, prefix):
    handler, base = manager
    result = run(script, base + prefix)
    assert result.returncode == 0 and "=PASS" in result.stdout
    assert handler.calls == ["login", "logout"]


@pytest.mark.parametrize("script", SCRIPTS)
@pytest.mark.parametrize("mode", ("insecure", "bad-scope", "denied", "expired", "not-cleared"))
def test_smoke_does_not_report_invalid_sessions_as_success(manager, script, mode):
    handler, base = manager
    handler.mode = mode
    result = run(script, base + "/beagle-api")
    assert result.returncode != 0 and "=FAIL" in result.stdout
    assert handler.calls == (["login"] if mode == "denied" else ["login", "logout"])
