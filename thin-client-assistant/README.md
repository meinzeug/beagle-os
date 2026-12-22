# Thin-Client Assistant

This directory contains the deployment-oriented endpoint path for Beagle OS.
It turns a Linux device or installer image into a dedicated Beagle Stream Client thin client that is bound to a Beagle-managed Beagle Stream Server VM.

## Structure

- `installer/` installation and setup menu scripts
- `runtime/` launch and preparation scripts
- `systemd/` system service units
- `templates/` runtime config and autostart templates
- `examples/` sample profile fragments
- `usb/` USB writer, live installer menu and local-disk installer
- `live-build/` bootable installer image definition

## Runtime model

The assistant is intentionally single-purpose:

- `Beagle` supplies the VM binding and profile metadata
- `Beagle Stream Server` runs inside the streamed VM
- `Beagle Stream Client` runs on the endpoint

The runtime launcher validates that the selected mode is `BEAGLE_STREAM_CLIENT` and then starts the configured Beagle Stream Server app.

## Install

```bash
sudo ./thin-client-assistant/installer/install.sh
```

## Bootable USB installer

The standalone writer script can be started as a normal user:

```bash
./thin-client-assistant/usb/pve-thin-client-usb-installer.sh
```

It escalates to `sudo` only for partitioning and writing the selected USB device.

When you download a VM-specific installer from the Beagle UI, Beagle first verifies the selected VM as a valid streaming target, prepares Beagle Stream Server if needed, and only then releases the installer download.
For operator rollouts, prefer the host-provided per-VM installer from:

```text
https://<beagle-host>/beagle-downloads/pve-thin-client-usb-installer-vm-<vmid>.sh
```

That installer already knows the matching payload URL and embeds the VM-specific Beagle profile directly into the USB medium.
When a graphical desktop is available, the writer prefers a GUI selection flow, and the generated live media boots into a graphical installer dashboard instead of a plain text-only menu.

List candidate targets before writing:

```bash
./thin-client-assistant/usb/pve-thin-client-usb-installer.sh --list-devices
```

The generated USB and the local install target both use a BIOS+UEFI-compatible GPT layout with a dedicated `bios_grub` partition for GRUB.

## Config file

The installer writes:

`/etc/pve-thin-client/thinclient.conf`

A profile typically includes:

- Beagle host, node and VMID
- Beagle Stream Server host and API URL
- Beagle Stream Client app, codec, decoder, bitrate and FPS
- Beagle Stream Server credentials or pairing PIN when unattended startup is desired

## External speakers on the analog jack

The audio watcher prefers a connected headphone jack or line output over the
internal speaker. It waits for the selected port before adjusting volume.
For onboard speakers, line out and explicitly configured external speakers,
it raises the unmuted 40% live-image preset to 100% once per port and session.
A saved 40% setting looks identical to the preset. The watcher preserves other
levels, channel balance and mute. It leaves USB audio and ordinary headphones
at their own levels.

On a dedicated live endpoint with powered speakers, plug them in and create
this empty file as root on the persistent medium.

```sh
touch /run/live/medium/pve-thin-client/state/external-speakers
```

The file applies to this device across image updates. BeagleStream alone gets
8 dB of gain with a stereo peak limiter at −1 dBFS. The physical output stays
the default. Images without the limiter from `swh-plugins` use direct playback.
The watcher falls back to direct playback if the filter loses its connection.

The same jack can also accept headphones. An observed unplug disables the
gain for the rest of the session. Remove the file before switching permanently
to headphones or booting with them connected. To restore the speaker setting
after an unplug, boot with the speakers connected and the file present.

## Operational note

A Beagle endpoint is not meant to behave like a generic workstation.
It is expected to boot straight into the assigned Beagle Stream Client session and stay aligned with the Beagle VM profile that generated it.
