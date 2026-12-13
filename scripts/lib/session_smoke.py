"""Exercise an actual login, check cookie scope and revoke only the test session."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from http.cookies import SimpleCookie
from urllib.parse import urlsplit


class SmokeError(Exception):
    """Only fixed messages and HTTP status codes may appear in the report."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _post(client, url, data, access=""):
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if access:
        headers["Authorization"] = "Bearer " + access
    req = urllib.request.Request(url, data=json.dumps(data).encode(), headers=headers)
    try:
        with client.open(req, timeout=30) as reply:
            if reply.status != 200:
                raise SmokeError(f"Unexpected HTTP {reply.status}")
            doc = json.load(reply)
            if not isinstance(doc, dict):
                raise SmokeError("Expected a JSON object")
            return doc, reply.headers
    except urllib.error.HTTPError as error:
        error.close()
        raise SmokeError(f"HTTP {error.code}") from None


def _check_cookie(headers, path, value):
    matches = []
    for line in headers.get_all("Set-Cookie", []):
        jar = SimpleCookie()
        jar.load(line)
        if "beagle_refresh_token" in jar:
            matches.append(jar["beagle_refresh_token"])
    if len(matches) != 1 or matches[0].value != value:
        raise SmokeError("Missing or inconsistent refresh cookie")
    cookie = matches[0]
    if not cookie["httponly"] or not cookie["secure"] or cookie["samesite"].lower() != "strict":
        raise SmokeError("Expected HttpOnly, Secure and SameSite=Strict")
    if cookie["path"] != path or cookie["domain"]:
        raise SmokeError("Refresh cookie has the wrong scope")
    age = cookie["max-age"]
    if not age.isdigit():
        raise SmokeError("Missing refresh cookie lifetime")
    if value and not 0 < int(age) <= 7 * 86400:
        raise SmokeError("Unexpected refresh cookie lifetime")
    if not value and int(age) != 0:
        raise SmokeError("Logout did not clear the refresh cookie")


def _check(base_url, username, password):
    base = base_url.rstrip("/")
    parsed = urlsplit(base)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username is not None or parsed.fragment or parsed.query):
        raise SmokeError("Invalid manager base URL")
    if parsed.scheme != "https" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SmokeError("Use HTTPS for remote manager checks")
    client = urllib.request.build_opener(_NoRedirect())
    auth = base + "/api/v1/auth"
    scope = urlsplit(auth).path
    data, headers = _post(client, auth + "/login", {"username": username, "password": password})
    access = data.get("access_token") if isinstance(data.get("access_token"), str) else ""
    refresh = data.get("refresh_token") if isinstance(data.get("refresh_token"), str) else ""
    try:
        if len(access) < 10 or not refresh:
            raise SmokeError("Incomplete session")
        if headers.get("X-Content-Type-Options") != "nosniff":
            raise SmokeError("Missing nosniff header")
        ttl = data.get("expires_in")
        if type(ttl) is not int or not 0 < ttl <= 86400:
            raise SmokeError("Unexpected access token lifetime")
        _check_cookie(headers, scope, refresh)
    finally:
        if refresh or access:
            logout, clear = _post(client, auth + "/logout", {"refresh_token": refresh}, access)
            if logout.get("revoked") is not True:
                raise SmokeError("Unable to revoke test session")
            _check_cookie(clear, scope, "")
    return "Session verified and revoked, cookie flags and path verified"


def check_session(base_url: str, username: str, password: str) -> tuple[bool, str]:
    try:
        return True, _check(base_url, username, password)
    except SmokeError as error:
        return False, str(error)
    except Exception as error:
        # Bodies, headers and exception messages may contain live credentials.
        return False, f"Session check failed ({type(error).__name__})"
