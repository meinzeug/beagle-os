"""Authenticated streaming HTTPS transport for the scoped Hetzner publisher."""
import hashlib
import hmac
import http.client
import json
import os
import secrets
import socket
import ssl
import sys
import time

HOST = "beagle-os.com"
IP = "91.99.217.84"
ROUTE = "/_beagle-publish/v1"


class TargetConnection(http.client.HTTPSConnection):
    def connect(self):
        # DNS can still be pointing to the former origin during a cutover.
        raw = socket.create_connection((IP, 443), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=HOST)
        except BaseException:
            raw.close()
            raise


def call(action, metadata=b"", files=()):
    scope = os.environ["BEAGLE_PUBLISH_SCOPE"]
    key = os.environ["BEAGLE_PUBLISH_TOKEN"].encode()
    at, nonce = str(int(time.time())), secrets.token_hex(16)
    size = str(len(metadata) + sum(p.stat().st_size for p in files))
    digest = hashlib.sha256(metadata).hexdigest()
    signed = "\n".join(("POST", ROUTE, scope, action, at, nonce, size, digest)).encode()
    headers = {"Authorization": "Beagle-HMAC " + hmac.new(key, signed, hashlib.sha256).hexdigest(),
               "X-Beagle-Key": scope, "X-Beagle-Action": action, "X-Beagle-Time": at,
               "X-Beagle-Nonce": nonce, "X-Beagle-Meta": digest, "Content-Length": size,
               "Content-Type": "application/octet-stream", "Connection": "close"}
    conn = TargetConnection(HOST, timeout=600, context=ssl.create_default_context())
    try:
        conn.putrequest("POST", ROUTE)
        for k, v in headers.items():
            conn.putheader(k, v)
        conn.endheaders()
        if metadata:
            conn.send(metadata)
        for path in files:
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    conn.send(chunk)
        reply = conn.getresponse()
        text = reply.read(400_001).decode()
        if reply.status != 200:
            raise RuntimeError(f"Beagle HTTPS returned HTTP {reply.status}: {text[:1000].strip()}")
        return text.strip()
    finally:
        conn.close()


def publish(kind, version, files, by_hash):
    manifest = (json.dumps({"version": version, "files": files}) + "\n").encode()
    for attempt in range(2):
        reservation = json.loads(call("plan-" + kind, manifest))
        missing = reservation["missing"]
        plan = (json.dumps(reservation) + "\n").encode()
        try:
            return call("publish-" + kind, manifest + plan, [by_hash[sha] for sha in missing])
        except RuntimeError as err:
            if "HTTP 409:" not in str(err) or attempt:
                raise
    raise RuntimeError("Publication did not complete")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"site-version", "verify-updates"}:
        raise SystemExit("Pass site-version or verify-updates")
    print(call(sys.argv[1]))
