# Start und Installation der Server-ISO am 12. Dezember 2026

## Veröffentlichter Stand

Die am 12. Dezember von `https://beagle-os.com/beagle-updates/` geladene Datei
`beagle-os-server-installer-amd64.iso` hatte die im öffentlichen `SHA256SUMS`
angegebene SHA-256-Prüfsumme
`ebdf6964432b947d1bea7e6755f5a1fb19ace4e3a4816ffa2db30909db5d80de`.
OVMF übersprang die virtuelle DVD. `xorriso -report_el_torito plain -report_system_area plain`
fand weder einen Bootkatalog noch einen Systembereich. Eine erfolgreiche
Prüfsummenprüfung allein erkannte diesen Fehler nicht.

## Firmware-Abnahme

Der Reparaturtest verwendete den Kernel, die Initramfs und das Live-Dateisystem
des veröffentlichten Mediums. Das Skript `scripts/assemble-server-installer-iso.sh`
ergänzte den Bootloader und das Beagle-Startmenü. Die SHA-256-Prüfsumme dieses
lokalen Prüfmusters war `11fcae38323c7b9ed11933624129885496c345cdb1d221adfb39383180e9b6ad`.

| Firmware | Medium | Beobachtung |
| --- | --- | --- |
| SeaBIOS | DVD | Installer ausführbar, Live-Dateisystem eingehängt |
| SeaBIOS | USB-Massenspeicher | Installer ausführbar, Live-Dateisystem eingehängt |
| OVMF (x86-64) | DVD | Installer ausführbar, Live-Dateisystem eingehängt |
| OVMF (x86-64) | USB-Massenspeicher | Installer ausführbar, Live-Dateisystem eingehängt |

Alle vier Starts gelangen in einer eigenen KVM-Testmaschine auf `srv1`.
Ein zweiter Durchlauf mit dem folgenden Befehl bestand auf einem separaten
Rechner. Der Test benötigt QEMU, SeaBIOS und OVMF. Jede Instanz erhält nur das
schreibgeschützte Installationsmedium. Das Skript prüft einen Befehl im
Gast nach dem automatischen seriellen Login.

```bash
python3 scripts/test-server-iso-boot.py /pfad/zur/beagle-os-server-installer-amd64.iso
```
