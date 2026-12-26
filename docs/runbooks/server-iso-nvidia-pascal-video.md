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

## Signed-source security check (2026-12-14)

**Hold this profile out of production.** The [Debian security tracker](https://security-tracker.debian.org/tracker/source-package/nvidia-graphics-drivers)
marks Trixie's 550.163.01-2 vulnerable (examples: CVE-2026-47604 and
CVE-2026-47596). The exact device and codecs worked on the manually prepared
test system; that is neither a security acceptance nor an installer test.

An isolated read-only check validated Debian InRelease signatures and apt
Packages SHA-256 against official Debian archive keys. Trixie offered
550.163.01-2 for nvidia-driver, nvidia-kernel-dkms, libnvcuvid1 and
libnvidia-encode1. Neither the signed trixie-updates nor the signed
trixie-security index offered any of those four packages at this check.

[NVIDIA’s Linux x86-64 580.196.11 support list](https://download.nvidia.com/XFree86/Linux-x86_64/580.196.11/README/supportedchips.html)
includes the exact GTX 1080 PCI ID 1B80; [NVIDIA bulletin 5861](https://nvidia.custhelp.com/app/answers/detail/a_id/5861)
lists R580 Linux 580.178.04 as the September 2026 fix for its covered issues.
This does not establish that 580.196.11 fixes all later advisories or is an
APT package. NVIDIA's [Debian 13 repository](https://developer.download.nvidia.com/compute/cuda/repos/debian13/x86_64/)
had a valid InRelease signature under its distribution-specific
[key 8793F200](https://github.com/NVIDIA/cuda-repo-management)
(full observed fingerprint 02182E60104FCDC26EAE1B8597A5D4CB8793F200,
InRelease timestamp 2026-12-08 00:26:45 UTC). Its authenticated index offered
no R580 versions of the four packages and no nvidia-driver-pinning-580 package.
An isolated APT dry run with Debian and that exact vendor source, an
R580-only allow-list and negative default vendor pin failed to resolve all four
requested R580 versions. It did not replace them with Debian 550 or newer
vendor branches. No package or keyring was installed.

Reopen only if a signed Debian 13 APT index supplies a coherent, supported,
patched Pascal driver/DKMS/codec set. Recheck current NVIDIA and Debian
advisories, require exact package versions on the intended branch and signed
source per package, and successfully resolve transitive dependencies in a
temporary amd64 Trixie environment with a negative vendor pin by default.
Also exercise one later permitted security upgrade with matched kernel
headers, then boot and test NVDEC/NVENC with a disposable physical GTX 1080
system. Do not substitute Debian 12/Ubuntu packages, a manually downloaded run
installer or a newer branch that dropped Pascal support. A green generic QEMU
base ISO check does not clear these gates.
