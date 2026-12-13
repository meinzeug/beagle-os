"""Report the current refresh's work without copying host command lines into the dashboard."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

# More specific operations take priority over their parent scripts.
STAGES = (
    ({"mksquashfs"}, "thin-client-squashfs", 68, "Root-Dateisystem wird komprimiert",
     "SquashFS packt das Live-System. Bei großen Abbildern kann die Anzeige länger unverändert bleiben."),
    ({"build-server-installimage.sh"}, "server-installimage", 84, "Server-Installimage wird gebaut",
     "Das Installationsarchiv für den Server wird vorbereitet."),
    ({"build-server-installer.sh"}, "server-installer", 80, "Server-ISO wird gebaut",
     "Die Server-ISO erhält die Startdateien und den Installer."),
    ({"iso-from-live", "xorriso", "grub-mkrescue"}, "thin-client-iso", 76, "Thinclient-ISO wird geschrieben",
     "Der Installer übernimmt Kernel, Initramfs und das vorbereitete Live-System in die ISO."),
    ({"mkinitramfs", "update-initramfs"}, "thin-client-initramfs", 58, "Boot-Image wird vorbereitet",
     "Das Live-System erzeugt die Startdateien für den Kernel."),
    ({"chroot_hooks"}, "thin-client-config", 54, "Live-System wird konfiguriert",
     "Die Installation richtet Dienste, Startmenü und Thinclient ein."),
    ({"chroot_install-packages", "apt-get", "dpkg"}, "thin-client-packages", 42, "Pakete werden installiert",
     "Das Live-System erhält Treiber, Firmware und die Programme für BeagleStream."),
    ({"binary_rootfs", "live-binary"}, "thin-client-binary", 64, "Live-Image wird zusammengesetzt",
     "Der Build bereitet das Dateisystem für den Start vom Installationsmedium vor."),
    ({"build-thin-client-installer.sh", "live-build"}, "thin-client-live-build", 35,
     "Thinclient wird gebaut", "Der Server bereitet das Live-System mit Bootloader und Installer vor."),
    ({"package.sh", "npm"}, "package", 28, "Downloads werden paketiert",
     "Quellarchiv, USB-Paket und Installationsskripte werden zusammengestellt."),
    ({"sha256sum"}, "checksums", 90, "Prüfsummen werden berechnet",
     "Der Server liest die fertigen Dateien, bevor er die Prüfsummen veröffentlicht."),
)
TOOLS = {"cp", "rsync", "gzip", "tar", "prepare-host-downloads.sh"}.union(*(names for names, *_ in STAGES))


def operation(argv: list[str]) -> str:
    """Return a fixed label for an actual program or script, never its arguments."""
    if not argv:
        return ""
    if os.path.basename(argv[0]) in {"bash", "sh", "dash", "python3"}:
        argv = argv[1:]
        while argv and argv[0] in {"-e", "-u", "-eu", "-B", "--"}:
            argv = argv[1:]
        if not argv or argv[0].startswith("-"):
            return ""
    cmd = os.path.basename(argv[0])
    if cmd == "build-thin-client-installer.sh" and argv[1:2] == ["--iso-from-live"]:
        return "iso-from-live"
    if cmd in TOOLS:
        return cmd
    if argv[0].startswith("/usr/lib/live/build/"):
        return "live-binary" if cmd.startswith("binary") else "live-build"
    if cmd == "lb" and argv[1:2] == ["build"]:
        return "live-build"
    return ""


def activity(root: int, lines: list[str], proc: Path = Path("/proc")) -> dict:
    children = defaultdict(list)
    for line in lines:
        fields = line.split()
        if len(fields) == 5 and all(f.isdecimal() for f in fields[:3]):
            children[int(fields[1])].append(fields)
    rows = []
    pending = [root]
    seen = {root}
    while pending:
        for pid, ppid, elapsed, cpu, memory in children[pending.pop()]:
            if int(pid) in seen:
                continue
            seen.add(int(pid))
            pending.append(int(pid))
            try:
                with (proc / pid / "cmdline").open("rb") as stream:
                    argv = stream.read(4096).decode(errors="replace").rstrip("\0").split("\0")
            except OSError:
                continue  # Short-lived processes often finish between ps and /proc.
            command = operation(argv)
            if command:
                rows.append({"pid": pid, "ppid": ppid, "elapsed_seconds": int(elapsed),
                             "cpu_percent": cpu, "mem_percent": memory, "command": command})
    names = {row["command"] for row in rows}
    result = {"active_processes": rows[:12],
              "hint": "Die Anzeige aktualisiert sich automatisch. Die Dauer hängt von Speicher und Auslastung ab."}
    for tools, step, progress, label, detail in STAGES:
        if names & tools:
            result.update(step=step, progress=progress, label=label, detail=detail)
            break
    return result


if __name__ == "__main__":
    result = subprocess.run(["ps", "-eo", "pid=,ppid=,etimes=,pcpu=,pmem="],
                            env={**os.environ, "LC_ALL": "C"}, stdout=subprocess.PIPE,
                            text=True, timeout=5, check=True)
    print(json.dumps(activity(int(sys.argv[1]), result.stdout.splitlines())))
