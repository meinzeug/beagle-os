from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def test_publish_public_update_artifacts_supports_prerelease_channel() -> None:
    script = (ROOT / "scripts" / "publish-public-update-artifacts.sh").read_text(encoding="utf-8")

    assert 'release_class_for_version()' in script
    assert 'beagle-downloads-prerelease-status.json' in script
    assert 'prereleases/$VERSION' in script
    assert 'release_class' in script
    assert 'artifact_base_url' in script
    assert '"$REMOTE_TARGET_TRIMMED/prereleases/$VERSION/"' in script
    assert '"$REMOTE_TARGET_TRIMMED/$STATUS_JSON_NAME"' in script


def test_publish_public_update_artifacts_keeps_stable_channel_separate() -> None:
    script = (ROOT / "scripts" / "publish-public-update-artifacts.sh").read_text(encoding="utf-8")

    assert 'beagle-downloads-status.json' in script
    assert 'PUBLIC_ARTIFACT_BASE_URL="$PUBLIC_BASE_URL"' in script
    assert 'STATUS_JSON_NAME="beagle-downloads-status.json"' in script


def test_prerelease_and_stable_survive_each_others_rsync(tmp_path: Path) -> None:
    script = tmp_path / "scripts" / "publish-public-update-artifacts.sh"
    script.parent.mkdir()
    shutil.copyfile(ROOT / "scripts" / script.name, script)
    mirror = tmp_path / "mirror"
    dist = tmp_path / "dist"
    dist.mkdir()
    mirror.mkdir()
    prerelease_status = mirror / "beagle-downloads-prerelease-status.json"
    stable_status = mirror / "beagle-downloads-status.json"
    payload = "pve-thin-client-usb-payload-latest.tar.gz"
    env = {
        **os.environ,
        "DIST_DIR": str(dist),
        "BEAGLE_PUBLIC_UPDATE_TARGET": str(mirror),
        "BEAGLE_SSH_KEY_FILE": os.devnull,
        "BEAGLE_SSH_KNOWN_HOSTS_FILE": os.devnull,
    }

    def publish(version: str) -> None:
        (tmp_path / "VERSION").write_text(version + "\n")
        artifacts = [
            payload, "beagle-os-latest.tar.gz", f"beagle-os-v{version}.tar.gz",
            f"beagle-kiosk-v{version}-linux-x64.AppImage", "kiosk-release.json",
            "kiosk-release-hash.txt", "Debian-1301-trixie-amd64-beagle-server.tar.gz",
        ]
        for media in ("beagle-os-installer", "beagle-os-server-installer"):
            artifacts.extend([media + ".iso", media + "-amd64.iso"])
        for launcher in ("usb-installer", "live-usb"):
            for label in ("latest", "v" + version):
                for ext in ("sh", "ps1"):
                    artifacts.append(f"pve-thin-client-{launcher}-{label}.{ext}")
        checksum = hashlib.sha256(version.encode()).hexdigest()
        for filename in artifacts:
            (dist / filename).write_text(version)
        (dist / "SHA256SUMS").write_text("".join(f"{checksum}  {name}\n" for name in artifacts))
        subprocess.run(["bash", str(script)], env=env, check=True, stdout=subprocess.DEVNULL)

    publish("1.0.0")
    stable_before = stable_status.read_bytes()
    publish("1.1.0-alpha.1")
    assert stable_status.read_bytes() == stable_before
    assert (mirror / payload).read_text() == "1.0.0"
    alpha_manifest = prerelease_status.read_bytes()
    alpha_dir = mirror / "prereleases" / "1.1.0-alpha.1"
    alpha_checksums = (alpha_dir / "SHA256SUMS").read_bytes()
    assert json.loads(alpha_manifest)["sha256sums_url"].endswith("/prereleases/1.1.0-alpha.1/SHA256SUMS")
    (mirror / "obsolete-stable-file").touch()
    publish("1.10.0")
    assert not (mirror / "obsolete-stable-file").exists()
    assert json.loads(stable_status.read_bytes())["version"] == "1.10.0"
    assert (mirror / payload).read_text() == "1.10.0"
    assert prerelease_status.read_bytes() == alpha_manifest
    assert (alpha_dir / "SHA256SUMS").read_bytes() == alpha_checksums
    assert (alpha_dir / payload).read_text() == "1.1.0-alpha.1"
