#!/usr/bin/env python3
"""Exercise real dashboard downloads on a disposable GitHub-hosted Windows runner."""
import functools
import http.server
import os
import secrets
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "beagle-host" / "services"))
from installer_script import InstallerScriptService
from installer_template_patch import InstallerTemplatePatchService


def render(directory: Path, url: str) -> dict[str, Path]:
    """Use only throwaway profiles. Nothing in this test contacts a real manager."""
    templates = ROOT / "thin-client-assistant" / "usb"
    shell = templates / "pve-thin-client-usb-installer.sh"
    patch = InstallerTemplatePatchService()
    vm = SimpleNamespace(name="USB Test", vmid=296, node="usb-test", status="running")
    service = InstallerScriptService(
        build_profile=lambda vm: {
            "expected_profile_name": "vm-296",
            "stream_host": "192.0.2.1",
            "beagle_stream_server_api_url": "https://192.0.2.1:47990",
            "update_enabled": False,
        },
        ensure_vm_secret=lambda vm: {
            "beagle_stream_server_username": "test",
            "beagle_stream_server_password": secrets.token_hex(16),
        },
        fetch_beagle_stream_server_identity=lambda vm, user: {},
        get_vm_config=lambda node, vmid: {"name": vm.name, "description": ""},
        hosted_installer_iso_file=directory / "unused.iso",
        hosted_installer_template_file=shell,
        hosted_live_usb_template_file=shell,
        issue_enrollment_token=lambda vm: (
            secrets.token_hex(24), {"thinclient_password": secrets.token_hex(16)}
        ),
        issue_installer_log_context=lambda **params: {"token": "", "session_id": ""},
        manager_pinned_pubkey="",
        parse_description_meta=lambda text: {},
        patch_installer_defaults=patch.patch_installer_defaults,
        patch_windows_installer_defaults=patch.patch_windows_installer_defaults,
        public_bootstrap_latest_download_url=lambda: "",
        public_installer_iso_url=lambda: url,
        public_manager_url="https://manager.invalid/beagle-api",
        public_payload_latest_download_url=lambda: "",
        public_server_name="manager.invalid",
        raw_shell_installer_template_file=shell,
        raw_windows_installer_template_file=templates / "pve-thin-client-usb-installer.ps1",
        safe_hostname=lambda name, vmid: "beagle-usb-test",
        beagle_stream_server_guest_user=lambda vm, config: "beagle",
    )
    scripts = {}
    for kind, renderer in (
        ("installer", service.render_windows_installer_script),
        ("live", service.render_windows_live_usb_script),
    ):
        data, filename = renderer(vm)
        scripts[kind] = directory / filename
        scripts[kind].write_bytes(data)
    return scripts


def main():
    if (sys.platform, os.getenv("GITHUB_ACTIONS"), os.getenv("BEAGLE_CI_RUNNER")) != (
        "win32", "true", "github-hosted"
    ):
        raise SystemExit("Use a disposable GitHub-hosted Windows runner.")
    media = ROOT / "dist" / "thin-client"
    iso = "beagle-os-installer-amd64.iso"
    if not all((media / name).is_file() for name in (iso, "SHA256SUMS")):
        raise SystemExit("Missing thin-client ISO or manifest")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(media))
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as folder, \
            http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        directory = Path(folder)
        url = f"http://127.0.0.1:{server.server_port}/{iso}"
        scripts = render(directory, url)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for kind, script in scripts.items():
                subprocess.run([
                    "powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                    str(Path(__file__).with_suffix(".ps1")), str(script), kind,
                ], check=True, timeout=900)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
