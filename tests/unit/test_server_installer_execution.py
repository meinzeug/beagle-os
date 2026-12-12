import os
from pathlib import Path
import re
import subprocess

INSTALLER = Path(__file__).resolve().parents[2] / "server-installer/live-build/config/includes.chroot/usr/local/bin/beagle-server-installer"


def shell_function(name):
    source = INSTALLER.read_text()
    return re.search(rf"^{name}\(\) \{{.*?^\}}$", source, re.M | re.S).group(0)


def test_failed_download_and_package_commands_retain_the_exit_code(tmp_path):
    setup = '''
set -eu
TARGET_MOUNT="$PWD/target"; mkdir -p "$TARGET_MOUNT/etc"
LOG_FILE="$PWD/status"
log() { :; }
wait_for_network() { :; }
sleep() { :; }
fail_step() { echo attempt >> calls; return 37; }
chroot_run() { fail_step; }
export BEAGLE_SERVER_INSTALL_RETRIES=2
'''
    for name in ("run_with_retry", "chroot_run_with_retry"):
        (tmp_path / "calls").write_text("")
        result = subprocess.run(["bash", "-c", setup + shell_function(name) + f"\n{name} test fail_step"],
                                cwd=tmp_path)
        assert result.returncode == 37
        assert (tmp_path / "calls").read_text().splitlines() == ["attempt", "attempt"]


def test_installer_handles_debian_group_collision_without_granting_its_membership(tmp_path):
    script = '''
set -eu
TARGET_MOUNT=/target INSTALL_PASSWORD=example
chroot() {
  shift
  case "$1" in
    id) return 1 ;;
    getent) [[ "$3" == "operator" ]] ;;
    useradd) printf '%s\\n' "$@" > "$PWD/$INSTALL_USERNAME.args" ;;
    chpasswd) read -r line; [[ "$line" == "$INSTALL_USERNAME:example" ]] ;;
    *) return 1 ;;
  esac
}
''' + shell_function("configure_admin_account") + '''
for INSTALL_USERNAME in operator dennis; do configure_admin_account; done
'''
    subprocess.run(["bash", "-c", script], cwd=tmp_path, env={**os.environ, "LC_ALL": "C"}, check=True)
    operator = (tmp_path / "operator.args").read_text().splitlines()
    assert operator[-5:] == ["--no-user-group", "--gid", "users", "--", "operator"]
    assert operator[operator.index("--groups") + 1] == "sudo"
    dennis = (tmp_path / "dennis.args").read_text().splitlines()
    assert "--gid" not in dennis and dennis[-1] == "dennis"


def test_host_stack_preserves_seed_values_in_chroot_environment(tmp_path):
    script = '''
set -eu
TARGET_MOUNT="$PWD/target" BUNDLED_BEAGLE_SOURCE_ARCHIVE=/absent BEAGLE_SOURCE_URL=https://example.test/source
BEAGLE_INSTALL_DIR=/opt/beagle INSTALL_HOSTNAME=lab BEAGLE_PUBLIC_UPDATE_BASE_URL=https://example.test
INSTALL_USERNAME=operator INSTALL_PASSWORD="$SAMPLE" INSTALL_CLUSTER_JOIN=yes INSTALL_CLUSTER_JOIN_TARGET="$SAMPLE"
install_mode_kind() { echo single; }
run_with_retry() { :; }
install() { :; }
chroot_run() {
  if [[ $1 == *install-beagle-host.sh* ]]; then
    [[ "$1" != *"$SAMPLE"* ]]
    bash -c '[[ "$BEAGLE_AUTH_BOOTSTRAP_PASSWORD" == "$SAMPLE" && "$BEAGLE_AUTH_BOOTSTRAP_USERNAME" == operator &&
               "$BEAGLE_CLUSTER_JOIN_TARGET" == "$SAMPLE" && "$BEAGLE_CLUSTER_JOIN_REQUESTED" == yes ]]'
    touch called
  fi
}
''' + shell_function("install_beagle_host_stack") + '\ninstall_beagle_host_stack\ntest -f called'
    subprocess.run(["bash", "-c", script], cwd=tmp_path, env={**os.environ, "SAMPLE": "a'b $HOME ; $(example)"}, check=True)


def test_dhcp_seed_installs_the_client_invoked_by_ifupdown2(tmp_path):
    setup = '''
set -eu
host_provider_kind() { echo beagle; }
chroot_run_with_retry() { printf '%s' "$2" > "$INSTALL_NETWORK_MODE.packages"; }
'''
    subprocess.run(["bash", "-c", setup + shell_function("install_host_provider_packages") + '''
for INSTALL_NETWORK_MODE in dhcp static; do install_host_provider_packages; done
'''], cwd=tmp_path, check=True)
    for mode in ("dhcp", "static"):
        packages = (tmp_path / f"{mode}.packages").read_text().split()
        assert "ifupdown2" in packages
        assert ("isc-dhcp-client" in packages) == (mode == "dhcp")


def test_unattended_installer_returns_original_error_without_command_text(tmp_path):
    script = 'log() { printf "%s\\n" "$*" >> reason; }\n' + shell_function("on_error")
    completed = subprocess.run(["bash", "-c", script + '\non_error 42 17 "sample-value"'],
                               cwd=tmp_path, stdin=subprocess.DEVNULL)
    assert completed.returncode == 42
    assert (tmp_path / "reason").read_text().strip() == "error: rc=42 line=17"
