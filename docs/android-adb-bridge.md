# Android phones through NetBridge

## USB data and file transfer

On an enrolled thin client, connect the phone with a data cable, unlock it and
select **File transfer**. The automatic Android exporter recognizes phones
with USB debugging enabled and an ADB interface, including combined MTP/ADB
devices. Approve the VM's debugging key on the phone for ADB access.

New native and live images include the Android userspace USB/IP exporter and
the USB/IP multiplexer. The monitor retries a busy interface every five
seconds and recognizes a replug even when the bus path is reused. The guest
attach service imports the device again when it becomes available. The thin
client's own ADB service has no access to physical USB devices.

Check `lsusb` first on the thin client and then on the VM. In the VM,
`adb devices -l` shows USB debugging devices. With MTP enabled, open
the phone in the file manager. If the phone is missing from the thin client's
own USB list, check the data cable and port. Charging alone does not establish
a data connection.

## Wireless debugging

Enable **Wireless debugging** on the phone. For its first connection, run
`adb pair IP:PAIRING_PORT` as the thin client's desktop user and enter the
code displayed on the phone. Then use `adb connect IP:CONNECTION_PORT` with
the address on the main wireless debugging screen. The managed server listens
at `127.0.0.1:5037` and uses ADB's discovery of paired TLS devices where
the ADB build and network support it. [Android wireless debugging](https://android.googlesource.com/platform/packages/modules/adb/+/HEAD/docs/dev/adb_wifi.md)

For a network without working discovery, put the phone's connection address
on one line in `/etc/beagle-os/adb-wireless-endpoint` on a native install.
On an installed live USB, use `pve-thin-client/state/adb-wireless-endpoint`
on its boot medium. A timer checks about every 30 seconds and reconnects
that address after a service or network interruption. If Android changes its
port while discovery is unavailable, update the saved address. Remove the
file to disable the explicit retry.

Native installs keep the pairing in the desktop user's home. Writable Beagle
live media store it under `pve-thin-client/state/adb-home/.android`. Use a
separate identity for each thin client and pair a newly installed client once.
Build a fresh image when upgrading a base image without the distro `adb`
package. A script-only overlay cannot supply its system libraries.

## Access wireless debugging from the VM

1. Create a dedicated SSH key on the VM and enroll its public key for the
   thin-client desktop account. Restrict it to the VM's address and ADB
   forwarding. An example entry for OpenSSH is shown below. Replace the
   documentation address and public key with those of the VM.

   ```text
   from="192.0.2.10",restrict,port-forwarding,permitopen="127.0.0.1:5037",permitlisten="localhost:1",command="/bin/false" ssh-ed25519 VM_PUBLIC_KEY
   ```

   On native installs add the entry to the user's `~/.ssh/authorized_keys`.
   On writable live media install the entry as the root-owned, readable file
   `pve-thin-client/state/adb-vm-authorized-key` (mode 0644). Restart
   `beagle-adb-local.service` after enrollment. On live boots the service
   links OpenSSH's default `~/.ssh/authorized_keys2` to this file if that
   path is free. If it is already in use, enroll the key through the existing
   SSH configuration.
2. Verify the thin client's SSH host key independently and record it in the
   VM's known-hosts file. Create `~/.config/beagle/adb-tunnel.env` on the
   VM with mode 0600 and set the paths and target for this installation.

   ```text
   BEAGLE_ADB_SSH_KEY=/home/user/.ssh/thinclient_key
   BEAGLE_ADB_KNOWN_HOSTS=/home/user/.ssh/known_hosts
   BEAGLE_ADB_SSH_TARGET=thinclient@192.0.2.20
   ```

3. From the repository on the VM, install and start the tunnel.

   ```sh
   install -D -m 0755 scripts/beagle-adb-tunnel ~/.local/bin/beagle-adb-tunnel
   install -D -m 0755 scripts/beagle-adb ~/.local/bin/beagle-adb
   install -D -m 0644 scripts/lib/beagle-adb-tunnel.service ~/.config/systemd/user/beagle-adb-tunnel.service
   systemctl --user daemon-reload
   systemctl --user enable --now beagle-adb-tunnel.service
   ~/.local/bin/beagle-adb devices -l
   ```

The tunnel retries after clean disconnects and transient network failures. If
SSH reports a changed host key, verify the replacement independently, update
the known-hosts file and restart the user service. For an application that
needs the wireless ADB server, set `ADB_SERVER_SOCKET=tcp:127.0.0.1:5038`
in that application's environment. USB devices and emulators continue to use
the VM's default ADB server. Wireless debugging supports shell access and
`adb pull` or `adb push`. MTP in the file manager requires USB.
