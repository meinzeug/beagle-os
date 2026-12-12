#!/usr/bin/python3
"""Authenticated loopback endpoint for GitHub Actions' immutable Beagle releases."""
import hashlib
import hmac
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROUTE = "/_beagle-publish/v1"
KEYS = {scope: Path(f"/etc/beagle-publish/{scope}.key").read_bytes().strip() for scope in ("all", "site")}
SEEN = "/var/lib/beagle-actions/nonces.sqlite"
RECEIVER = "/usr/local/libexec/beagle-publish"
ACTIONS = {"plan-site", "publish-site", "plan-updates", "publish-updates", "verify-updates", "site-version"}
OPERATIONS = threading.BoundedSemaphore(4)


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def check(ok, status, message):
    if not ok:
        raise RequestError(status, message)


def consume_nonce(scope, nonce, now):
    with sqlite3.connect(SEEN, timeout=5) as conn:
        conn.execute("DELETE FROM nonces WHERE expiry < ?", (now,))
        try:
            conn.execute("INSERT INTO nonces(scope, nonce, expiry) VALUES (?, ?, ?)", (scope, nonce, now + 601))
        except sqlite3.IntegrityError:
            raise RequestError(403, "invalid authorization") from None


class Handler(BaseHTTPRequestHandler):
    server_version = "BeaglePublisher"
    sys_version = ""

    def log_message(self, fmt, *args):
        # Access logs belong to the Beagle vhost. Never log headers, bodies or secrets here.
        return

    def reply(self, status, payload):
        body = payload.encode() + b"\n"
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def authenticate(self):
        check(self.path == ROUTE, 404, "not found")
        action = self.headers.get("X-Beagle-Action", "")
        scope = self.headers.get("X-Beagle-Key", "")
        at = self.headers.get("X-Beagle-Time", "")
        nonce = self.headers.get("X-Beagle-Nonce", "")
        digest = self.headers.get("X-Beagle-Meta", "")
        length = self.headers.get("Content-Length", "")
        check(not self.headers.get("Transfer-Encoding") and re.fullmatch(r"[0-9]{1,11}", length), 400, "content length required")
        check(scope in KEYS and action in ACTIONS and re.fullmatch(r"[0-9]{10}", at)
              and re.fullmatch(r"[a-f0-9]{32}", nonce) and re.fullmatch(r"[a-f0-9]{64}", digest), 401, "invalid authorization")
        now = int(time.time())
        check(abs(now - int(at)) <= 300, 403, "invalid authorization")
        signed = "\n".join(("POST", ROUTE, scope, action, at, nonce, length, digest)).encode()
        expected = "Beagle-HMAC " + hmac.new(KEYS[scope], signed, hashlib.sha256).hexdigest()
        check(hmac.compare_digest(self.headers.get("Authorization", ""), expected), 401, "invalid authorization")
        check(scope == "all" or action in {"site-version", "plan-site", "publish-site"}, 403, "insufficient permission")
        size = int(length)
        limit = (8 * 1024**3 if action == "publish-updates" else 128 * 1024**2) if action.startswith("publish-") else 2_000_000
        check(size <= limit, 413, "request too large")
        consume_nonce(scope, nonce, now)
        return scope, action, digest, size

    def perform(self, scope, action, digest, size):
        if action.startswith("publish-"):
            return self.publish(scope, action, digest, size)
        body = self.rfile.read(size)
        check(len(body) == size and hmac.compare_digest(hashlib.sha256(body).hexdigest(), digest), 400, "invalid metadata digest")
        proc = subprocess.run([RECEIVER, scope], env=dict(os.environ, SSH_ORIGINAL_COMMAND="beagle-" + action, BEAGLE_PUBLISH_HTTP="1"),
                              input=body, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
        check(proc.returncode == 0, 422, proc.stderr.decode(errors="replace")[:1000] or "validation failed")
        return proc.stdout.decode().strip()

    def publish(self, scope, action, digest, size):
        # Only the manifest and ordered missing-hash list are buffered. Payloads
        # are individually checked by the SSH receiver used for local publication.
        manifest = self.rfile.readline(min(size, 2_000_000))
        remaining = size - len(manifest)
        wanted = self.rfile.readline(min(remaining, 400_000))
        remaining -= len(wanted)
        check(manifest.endswith(b"\n") and wanted.endswith(b"\n")
              and hmac.compare_digest(hashlib.sha256(manifest + wanted).hexdigest(), digest), 400, "invalid publication metadata")
        with subprocess.Popen([RECEIVER, scope], env=dict(os.environ, SSH_ORIGINAL_COMMAND="beagle-" + action, BEAGLE_PUBLISH_HTTP="1"),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                proc.stdin.write(manifest)
                proc.stdin.flush()
                ready = proc.stdout.readline(400_000)
                check(bool(ready), 422, "release preflight failed")
                check(json.loads(wanted) == json.loads(ready), 409, "generation changed, request a fresh plan")
                while remaining:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    check(bool(chunk), 400, "upload incomplete")
                    proc.stdin.write(chunk)
                    remaining -= len(chunk)
                proc.stdin.close()
                result = proc.stdout.read(4096)
                check(proc.wait(timeout=600) == 0, 422, proc.stderr.read(1000).decode(errors="replace") or "publication failed")
                return result.decode().strip()
            finally:
                # A stale plan, interrupted upload or dropped client must never
                # publish an empty/reused generation merely because stdin closed.
                if proc.poll() is None:
                    proc.terminate()
                if not proc.stdin.closed:
                    try:
                        proc.stdin.close()
                    except BrokenPipeError:
                        pass

    def do_POST(self):
        self.connection.settimeout(120)
        locked = False
        try:
            scope, action, digest, size = self.authenticate()
            locked = OPERATIONS.acquire(blocking=False)
            check(locked, 429, "publisher busy")
            self.reply(200, self.perform(scope, action, digest, size))
        except RequestError as error:
            self.reply(error.status, str(error))
        except (BrokenPipeError, OSError, ValueError, subprocess.SubprocessError, sqlite3.Error):
            try:
                self.reply(400, "request aborted")
            except OSError:
                pass
        finally:
            if locked:
                OPERATIONS.release()


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(8)
        return sock, addr


if __name__ == "__main__":
    with sqlite3.connect(SEEN) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS nonces(scope TEXT NOT NULL, nonce TEXT NOT NULL, expiry INTEGER NOT NULL, PRIMARY KEY(scope, nonce))")
    Server(("127.0.0.1", 48239), Handler).serve_forever()
