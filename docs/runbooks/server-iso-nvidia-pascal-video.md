# Optional GTX 1080 video acceleration during server installation

The standard installer does not activate NVIDIA's proprietary driver or change
VFIO ownership. With a detected, unassigned GTX 1080 (PCI ID `10de:1b80`),
the installer can ask whether to install video acceleration from Debian
`non-free`. For a seeded installation, the corresponding deliberate opt-in is:

```yaml
gpu_acceleration: nvidia-pascal
```

Omitting the setting or using `off` leaves the standard installation unchanged.
A different or additional unsupported NVIDIA graphics device, an existing
VFIO assignment, or active/unknown Secure Boot is a reason to skip the optional
driver. The installer never disables Secure Boot or enrolls an unsigned module.

This profile uses the signed Debian Trixie archive, not a vendor script or
bundled proprietary driver. It uses a temporary signed APT source and exits without changing the normal
repository configuration. The existing standard installer must already have
provided the GP104 firmware; the video profile does not fetch it a second time.
It downloads all selected packages before applying them, restricts the GTX 1080 driver to Debian's tested 550 branch, and checks
the selected kernel headers/module and regenerates its initramfs. If the signed
package index or the whole matching driver set cannot be downloaded, the base
installation continues without the optional driver. The standard live
ISO-to-disk bootstrap still requires networking independently of this profile.

Debian's [NVIDIA driver](https://packages.debian.org/trixie/nvidia-driver) is
separate from [GPU firmware](https://packages.debian.org/trixie/firmware-nvidia-graphics).
On the physical GTX 1080, firmware plus Nouveau exposed VA video processing,
not H.264 encoding/decoding. The Debian 550.163.01 driver and codec setup
was verified after reboot on the separate test server with a 90-frame synthetic
H.264 NVDEC→NVENC transcode. That physical result does not verify this installer
profile. To accept a new image, boot the freshly installed system by itself,
confirm the loaded NVIDIA module, then verify an explicitly selected
hardware-to-hardware transcode has no fallback. GPU passthrough is separate.

## Acceptance before production

A standard QEMU run can verify installation without GPU, but cannot verify the
physical GTX 1080 driver path. Before marking it production-ready, prove a
repeatable, narrowly scoped signed Debian security-update path for the opted-in
proprietary driver and codec packages, test a supported 550 update with matched
DKMS/kernel headers, and confirm the ordinary installation leaves no non-free
driver source. The installer currently deliberately leaves no persistent
proprietary APT source, so it does not enable ongoing proprietary driver
security updates by itself.
