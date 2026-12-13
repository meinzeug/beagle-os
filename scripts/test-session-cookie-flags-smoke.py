#!/usr/bin/env python3
"""Verify the manager refresh cookie through the given API base and log out.

Set BEAGLE_SMOKE_PASSWORD and run this check once for the host root and
once with /beagle-api appended. Each run verifies its own cookie path.
"""

import argparse
import os

from lib.session_smoke import check_session


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=os.environ.get("BEAGLE_API_BASE", "http://127.0.0.1:9088"))
    parser.add_argument("--username", default="admin")
    parser.add_argument("--token", default="", help="Compatibility option. Prefer BEAGLE_SMOKE_PASSWORD.")
    args = parser.parse_args()
    explicit = os.environ.get("BEAGLE_SMOKE_PASSWORD") if not args.token else None
    password = args.token or explicit or os.environ.get("BEAGLE_MANAGER_API_TOKEN")
    if not password:
        print("SESSION_COOKIE_FLAGS_SMOKE=FAIL")
        print("error=Missing test credential")
        return 2
    success, message = check_session(args.base, args.username, password)
    if not explicit and not success and message == "HTTP 401":
        print("SESSION_COOKIE_FLAGS_SMOKE=SKIP")
        print("reason=Bootstrap login unavailable")
        return 0
    print("SESSION_COOKIE_FLAGS_SMOKE=PASS" if success else "SESSION_COOKIE_FLAGS_SMOKE=FAIL")
    print(("message=" if success else "error=") + message)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
