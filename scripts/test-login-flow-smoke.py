#!/usr/bin/env python3
"""Check manager login, session lifetime and logout. Prefer BEAGLE_SMOKE_PASSWORD."""

import argparse
import os

from lib.session_smoke import check_session


def test_login_flow(base_url: str, username: str, password: str) -> tuple[bool, str]:
    return check_session(base_url, username, password)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=os.environ.get("BEAGLE_API_BASE", "http://127.0.0.1:9088"))
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", default="", help="Compatibility option. Prefer BEAGLE_SMOKE_PASSWORD.")
    args = parser.parse_args()
    explicit = args.password or os.environ.get("BEAGLE_SMOKE_PASSWORD")
    password = explicit or os.environ.get("BEAGLE_MANAGER_API_TOKEN")
    if not password:
        print("LOGIN_SMOKE=SKIP")
        print("reason=No test credential provided")
        return 0
    success, message = test_login_flow(args.base, args.username, password)
    if not explicit and not success and message == "HTTP 401":
        print("LOGIN_SMOKE=SKIP")
        print("reason=Bootstrap login unavailable")
        return 0
    print("LOGIN_SMOKE=PASS" if success else "LOGIN_SMOKE=FAIL")
    print(("message=" if success else "reason=") + message)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
