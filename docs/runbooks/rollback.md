# Beagle-OS-Host auf einen gesicherten Stand zurücksetzen

Am 12. Dezember 2026 wurde ein vollständiger Host-Rollback von Rolling 8.3.20 auf Stable 8.3.19 an einem virtualisierten UEFI-Host geprüft. Der Test umfasste Kontrollzustand, Benutzeranmeldung, VM-Inventar, Gastdisk und den anschließenden Gaststart.

## Wann und von welchem Stand wiederherstellen

Wenn nach einem Update ein Gast fehlt, sich Administratoren aussperren oder Datenprüfungen abweichen, zuerst Zeitpunkt und Umfang bestimmen. Bei einem Host-Rollback gehen Änderungen seit dem gewählten Sicherungspunkt verloren. Aktuelle Kundendaten auf separaten Volumes und neue VM-Definitionen vor dem Zurücksetzen sichern. Den Wiederanlauf mit den betroffenen Nutzern abstimmen. [Update](update.md)

## Virtualisierter Host mit QCOW2 und UEFI

1. **Sicherungspunkt vor dem Update.** VMs geordnet herunterfahren und auch den Beagle-Host ausschalten. Am äußeren Hypervisor alle beschreibbaren Disks, Storage-Pools und die zur Maschine gehörende UEFI-Variablendatei identifizieren. Im Test enthielt die Hostdisk auch die zu schützende Gastdisk. Auf der ausgeschalteten Hostdisk mit `qemu-img snapshot -c <name> <hostdisk.qcow2>` den Sicherungspunkt anlegen. UEFI-Variablen separat kopieren und den passenden Snapshot-Namen vermerken. Eine unabhängige Sicherung schützt zusätzlich vor Ausfall des Datenträgers.
2. **Rollback vorbereiten.** Dienste und Schreibzugriffe beenden und den Host geordnet ausschalten. Am Hypervisor prüfen, dass keine QEMU-Instanz mehr auf die betroffenen Dateien schreibt. Mit `qemu-img snapshot -l <hostdisk.qcow2>` den verfügbaren Sicherungspunkt und die zugehörige EFI-Kopie identifizieren.
3. **Wiederherstellen.** Auf der ausgeschalteten Maschine `qemu-img snapshot -a <name> <hostdisk.qcow2>` anwenden. Die dazugehörigen EFI-Variablen unter Beibehaltung der Dateirechte wiederherstellen. Bei mehreren beschreibbaren Datenträgern alle Teile desselben Sicherungspunkts zusammenführen. Externe Volumes anhand ihrer eigenen Sicherung behandeln.
4. **Prüfen.** Host vom Systemdatenträger starten. Version, Commit, Anmeldung und VM-Inventar kontrollieren. Die UUID und den Hash des noch gestoppten Referenzgasts vergleichen. Danach den Gast starten und den vorgesehenen Dienst oder Login prüfen.

Bei einem physischen Host richtet sich das Einspielen nach dessen Storage- und Backupverfahren. Die hier beschriebene QCOW2-Reihenfolge setzt einen äußeren Hypervisor voraus. [Backup und Restore](backup-restore.md)

## Abnahme am 12. Dezember 2026

Nach dem Upgrade wurde die ursprüngliche VM 298 über das Dashboard gelöscht. Eine neue VM erhielt dieselbe ID und eine andere Domain-UUID. Vor dem Rollback waren auch diese Ersatz-VM und ihre externe Disk entfernt. Der gespeicherte Hoststand wurde anschließend auf demselben Testsystem aktiviert.

| Prüfung | Ergebnis nach dem Rollback |
| --- | --- |
| Hostsoftware | Stable 8.3.19, Commit `bfe9550f6443bc4b09e8cf1605cec3bcfb18223f` |
| Zugriff | Anmeldung mit dem ursprünglichen Konto. Health, Inventar und Virtualisierungsübersicht lieferten HTTP 200. |
| Inventar | Der ursprüngliche Gast `r1-abnahme` war wieder unter VM-ID 298 eingetragen. |
| Gastidentität | UUID `8f66edf5-2b0e-45bb-b463-245ef78f3a7f` |
| Gastdisk vor dem Start | SHA-256 `737707f4ed989e221731b550b0743601bc9ec76fd7d508cb031e90453d271eea`, identisch mit der Sicherung. |
| Gaststart | Der wiederhergestellte Gast zeigte einen neuen seriellen Login-Prompt `r4-298 login:` und fuhr anschließend per ACPI herunter. |
