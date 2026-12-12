from __future__ import annotations

import base64
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SERVICES = Path(__file__).resolve().parents[2] / "beagle-host" / "services"
if str(SERVICES) not in sys.path:
    sys.path.insert(0, str(SERVICES))

from runtime_environment import RuntimeEnvironmentService, manager_certificate_file


def test_manager_certificate_follows_installed_proxy_and_supports_overrides(tmp_path):
    proxy = tmp_path / "tls" / "beagle-proxy.crt"
    legacy = tmp_path / "manager-ssl.pem"
    assert manager_certificate_file({}, tmp_path) == proxy
    legacy.touch()
    assert manager_certificate_file({}, tmp_path) == legacy
    proxy.parent.mkdir()
    proxy.touch()
    assert manager_certificate_file({}, tmp_path) == proxy
    env = {"BEAGLE_PROXY_TLS_DIR": "/custom/tls", "BEAGLE_MANAGER_CERT_FILE": " "}
    assert manager_certificate_file(env, tmp_path) == Path("/custom/tls/beagle-proxy.crt")
    env["PVE_DCV_PROXY_CERT_FILE"] = "/custom/nginx.pem"
    assert manager_certificate_file(env, tmp_path) == Path("/custom/nginx.pem")
    env["BEAGLE_MANAGER_CERT_FILE"] = "/custom/manager.pem"
    assert manager_certificate_file(env, tmp_path) == Path("/custom/manager.pem")


@pytest.mark.skipif(not shutil.which("openssl"), reason="requires OpenSSL")
def test_pin_recovers_after_first_install_and_changes_with_the_public_key(tmp_path):
    cert = manager_certificate_file({}, tmp_path)
    service = RuntimeEnvironmentService(manager_cert_file=cert, public_stream_host_raw="")
    assert service.manager_pinned_pubkey() == ""
    cert.parent.mkdir()
    cert.write_text("not a certificate")
    assert service.manager_pinned_pubkey() == ""
    pins = []
    for _ in range(2):
        private = tmp_path / "qa-key.pem"
        replacement = tmp_path / "replacement.crt"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
             "-nodes", "-days", "1", "-subj", "/CN=manager.invalid",
             "-keyout", str(private), "-out", str(replacement)],
            check=True, capture_output=True, timeout=15,
        )
        replacement.replace(cert)
        public = subprocess.check_output(
            ["openssl", "pkey", "-in", str(private), "-pubout", "-outform", "DER"], timeout=10,
        )
        expected = "sha256//" + base64.b64encode(hashlib.sha256(public).digest()).decode()
        assert service.manager_pinned_pubkey() == expected
        assert service.manager_pinned_pubkey() == expected
        pins.append(expected)
    assert pins[0] != pins[1]
    cert.unlink()
    assert service.manager_pinned_pubkey() == ""
