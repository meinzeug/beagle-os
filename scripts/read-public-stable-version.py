#!/usr/bin/env python3
"""Read the actual published stable version from the configured Beagle origin."""
import json
import re
import ssl
import sys

from public_https import HOST, TargetConnection

STATUS_PATH = "/beagle-updates/beagle-downloads-status.json"
STABLE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
LIMIT = 64 * 1024


def stable_version(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= LIMIT:
        raise ValueError("Invalid stable manifest size")
    status = json.loads(raw)
    if not isinstance(status, dict):
        raise ValueError("Invalid stable manifest")
    version = status.get("version")
    if (not isinstance(version, str) or not STABLE.fullmatch(version)
            or status.get("channel") != "stable" or status.get("release_class") != "stable"):
        raise ValueError("No exact stable version from the live manifest")
    return version


def main():
    conn = TargetConnection(HOST, timeout=15, context=ssl.create_default_context())
    try:
        conn.request("GET", STATUS_PATH, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
        response = conn.getresponse()
        if response.status != 200:
            raise OSError("Public manifest returned " + str(response.status))
        print(stable_version(response.read(LIMIT + 1)))
    except (OSError, ValueError) as error:
        print("Cannot resolve published Beagle version: " + type(error).__name__, file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
