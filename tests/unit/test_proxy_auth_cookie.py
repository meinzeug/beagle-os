from pathlib import Path


INSTALLER = Path(__file__).resolve().parents[2] / "scripts/install-beagle-proxy.sh"


def test_auth_cookie_uses_the_browser_path_on_both_routes() -> None:
    script = INSTALLER.read_text(encoding="utf-8")
    direct = script.split("location ^~ /api/v1/auth/ {", 1)[1].split("\n    }", 1)[0]
    dashboard = script.split("location ^~ /beagle-api/api/v1/auth/ {", 1)[1].split("\n    }", 1)[0]
    for location in (dashboard, direct):
        assert "proxy_pass ${BEAGLE_API_UPSTREAM}/api/v1/auth/;" in location
    assert "proxy_cookie_path" not in direct
    rule = "proxy_cookie_path /api/v1/auth /beagle-api/api/v1/auth;"
    assert rule in dashboard
    assert script.count(rule) == 1
