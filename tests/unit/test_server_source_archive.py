import os
import shutil
import subprocess
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "scripts/build-server-source-archive.sh"
SERVICES = ROOT / "scripts/install-beagle-host-services.sh"


def test_released_source_keeps_revision_after_version_stamping(tmp_path):
    repo = tmp_path / "source"
    repo.mkdir()
    for name in ("beagle-kiosk", "beagle-host", "beagle-os", "core", "docs", "extension",
                 "providers", "scripts", "server-installer", "thin-client-assistant", "website"):
        (repo / name).mkdir()
    third_party = Path("third_party/usbip-extender")
    shutil.copytree(ROOT / third_party, repo / third_party)
    wallpaper = Path("assets/branding/beagle-cyberpunk-wallpaper.png")
    (repo / wallpaper).parent.mkdir(parents=True)
    (repo / wallpaper).write_bytes((ROOT / wallpaper).read_bytes()[:64])
    for name in ("README.md", "LICENSE", "CHANGELOG.md", "VERSION", ".gitignore"):
        (repo / name).write_text("baseline\n")
    executable = repo / "scripts/run.sh"
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o700)

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    git("init", "--quiet")
    git("add", ".")
    git("-c", "user.name=Builder", "-c", "user.email=builder@example.invalid",
        "commit", "--quiet", "--message", "source")
    revision = git("rev-parse", "HEAD")
    local_files = (
        "beagle-kiosk/node_modules/electron/binary", "beagle-kiosk/dist/kiosk.AppImage",
        "beagle-kiosk/kiosk.conf", "beagle-kiosk/games.json", "scripts/.env.local",
        "scripts/__pycache__/helper.pyc", "docs/refactor/internal", "docs/lasthope/plan",
    )
    ignore = repo / ".git/info/exclude"
    with ignore.open("a") as rules:
        for path in local_files:
            print("/" + path, file=rules)
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).touch()
    (repo / "VERSION").write_text("8.3.21\n")
    (repo / "README.md").chmod(0o600)
    (repo / "website").chmod(0o700)
    archive = tmp_path / "source.tar.gz"
    subprocess.run([BUILDER, repo, archive], check=True)
    with tarfile.open(archive) as bundle:
        assert bundle.extractfile(str(wallpaper)).read().startswith(b"\x89PNG\r\n\x1a\n")
        for name in ("0001-preserve-active-configuration.patch", "LICENSE-APACHE", "LICENSE-MIT"):
            assert bundle.extractfile(str(third_party / name)).read() == (ROOT / third_party / name).read_bytes()
        assert bundle.extractfile("VERSION").read() == b"8.3.21\n"
        assert bundle.extractfile(".beagle-source-commit").read().decode().strip() == revision
        assert set(bundle.getnames()).isdisjoint(local_files)
        assert bundle.getmember("README.md").mode == 0o644
        assert bundle.getmember("website").mode == 0o755
        assert bundle.getmember("scripts/run.sh").mode == 0o755
        assert bundle.getmember(".beagle-source-commit").mode == 0o644
        assert all(m.uid == 0 and m.gid == 0 for m in bundle.getmembers())

    (repo / "scripts" / "local-only.sh").write_text("echo local\n")
    subprocess.run([BUILDER, repo, archive], check=True)
    with tarfile.open(archive) as bundle:
        assert "scripts/local-only.sh" in bundle.getnames()
        assert ".beagle-source-commit" not in bundle.getnames()


def test_extracted_revision_is_consumed_without_git_metadata(tmp_path):
    source = SERVICES.read_text()
    function = source[source.index("write_installed_commit_stamp()"):source.index("\npath_avail_bytes()")]
    stamp = tmp_path / "installed"
    env = dict(os.environ, ROOT_DIR=str(tmp_path), INSTALLED_COMMIT_FILE=str(stamp),
               BEAGLE_CONTROL_USER="root")
    marker = tmp_path / ".beagle-source-commit"
    for content in ("invalid revision", "ab" * 20):
        marker.write_text(content + "\n")
        subprocess.run(["bash", "-ec", function + "\nwrite_installed_commit_stamp"], env=env, check=True)
        if content.startswith("invalid"):
            assert not stamp.exists()
        else:
            assert stamp.read_text().strip() == content
