"""Render the host's public download page from its published artifact manifest."""

import json
from html import escape
from pathlib import Path
from string import Template
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit


def render(directory: Path) -> None:
    data = json.loads((directory / "beagle-downloads-status.json").read_text(encoding="utf-8"))
    fields = {
        "vm_installer_url_template": "USB-Installer für eine VM",
        "vm_windows_installer_url_template": "Windows-Installer für eine VM",
        "vm_live_usb_url_template": "Live-USB für eine VM",
        "vm_windows_live_usb_url_template": "Windows-Live-USB für eine VM",
        "installer_sha256": "SHA256 des Installers",
        "payload_sha256": "SHA256 des Datenpakets",
        "bootstrap_sha256": "SHA256 des Bootstrap-Pakets",
    }
    details = "".join(
        f"<dt>{label}</dt><dd><code>{escape(str(data[key]))}</code></dd>"
        for key, label in fields.items() if data.get(key)
    )
    iso = str(data["installer_iso_url"])
    if urlsplit(iso).scheme not in {"https", "http", ""}:
        raise ValueError("Invalid installer ISO URL")
    template = Template(Path(__file__).with_name("download_index.html").read_text(encoding="utf-8"))
    html = template.substitute(server_name=escape(str(data["server_name"])), version=escape(str(data["version"])),
                               installer_iso_url=escape(iso), details=details)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as output:
        output.write(html)
        temp = Path(output.name)
    temp.chmod(0o644)
    temp.replace(directory / "beagle-downloads-index.html")


if __name__ == "__main__":
    import sys
    render(Path(sys.argv[1]))
