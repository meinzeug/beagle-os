"""E2E test fixtures for tests against a live Beagle host (srv1/srv2).

GoAdvanced Plan 10 Schritt 7.

Environment variables (set in CI as secrets or locally — NEVER committed):
    BEAGLE_E2E_URL    — or BEAGLE_E2E_BASE_URL, including any proxy prefix
    BEAGLE_E2E_TOKEN  — Bearer token for an admin account on the target host

All E2E tests are automatically skipped without a target URL and token.
"""
from __future__ import annotations

import pytest

from tests.e2e.helpers import _BASE_URL, _TOKEN, E2EHttpClient


@pytest.fixture(scope="session")
def e2e_client():
    """Live E2E HTTP client.  Tests are skipped when BEAGLE_E2E_TOKEN is missing."""
    if not (_TOKEN and _BASE_URL):
        pytest.skip("E2E target or token not set")
    return E2EHttpClient(_BASE_URL, _TOKEN)
