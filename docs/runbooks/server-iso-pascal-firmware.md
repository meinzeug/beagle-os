# GTX 1080 firmware without embedding NVIDIA binaries in the server ISO

The installer detects an unassigned GTX 1080 by PCI vendor/device 10de:1b80
and display class. It does not bind drivers or touch devices using VFIO.

The live ISO does not contain GP104 firmware. After installing the target's
Debian base, the installer checks for five GP104 files. If absent, it fetches
[firmware-nvidia-graphics](https://packages.debian.org/trixie/all/firmware-nvidia-graphics/filelist)
from Debian Trixie's signed non-free-firmware archive. The source, package
lists and downloads are temporary. If Debian cannot be verified or reached,
installation continues without this optional firmware. The existing Debian
bootstrap remains online; it does not become an offline installation.

Debian's copy of the NVIDIA redistribution terms has an OSI-licensed OS
condition. Downloading directly onto the user’s system avoids redistributing
NVIDIA firmware in Beagle media. Firmware alone does not provide NVENC, NVDEC
or GPU passthrough; the optional driver profile is separate.
