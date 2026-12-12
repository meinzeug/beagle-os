# Update eines Beagle-OS-Hosts

Die Repo-Automatik aktualisiert die Hostsoftware. Für die Abnahme am 12. Dezember 2026 lief der reguläre Update-Dienst auf einem isolierten, per UEFI installierten Host mit einer bereits provisionierten VM. Die Prüfung umfasst diesen Upgrade-Pfad und die Daten der Test-VM.

## Vor dem Update

1. Im Dashboard unter **Einstellungen → Updates** den Kanal, die installierte Version, den Commit und die Zielversion erfassen. Stable folgt einem Release-Tag. Rolling folgt dem gewählten Branch.
2. Wartungsfenster mit den Kunden abstimmen. Aktive Streams und laufende VMs erfassen. Auf einem Cluster den Zustand der anderen Knoten und die Verfügbarkeit der benötigten Datenträger prüfen.
3. Einen wiederherstellbaren Stand von Hostkonfiguration, Schlüsseln, Kontrollzustand, VM-Definitionen und VM-Datenträgern sichern. Bei einem virtualisierten Host mit UEFI gehören die EFI-Variablen dazu. Die Sicherung externer Storage-Pools separat prüfen. [Backup und Restore](backup-restore.md)
4. Für den nachfolgenden Vergleich Version und vollständigen Commit von `/opt/beagle/VERSION` und `/opt/beagle/.beagle-installed-commit` ablesen. Für eine ausgewählte VM die UUID mit `virsh domuuid <domain>` und einen prüfbaren Datenstand vermerken. Disk-Hashes während des Stillstands ermitteln.

## Update auslösen und prüfen

1. Unter **Einstellungen → Updates** den vorgesehenen Kanal auswählen, die Repo-Automatik speichern und die Update-Prüfung auslösen. Über die authentifizierte API lassen sich die Einstellungen mit `PUT /beagle-api/api/v1/settings/updates/repo-auto` speichern und die Prüfung mit `POST /beagle-api/api/v1/settings/updates/repo-auto/check` starten. Ein laufender Updater kann den Webdienst kurz neu starten.
2. In den Repo-Details installierten und entfernten Commit verfolgen. Auf dem Host zeigt `/var/lib/beagle/repo-auto-update-status.json` den Stand. Nach erfolgreicher Anwendung muss der installierte Commit zum vorgesehenen Ziel passen. Der separat laufende Artefaktaufbau hat einen eigenen Status unter **Installationsmedien**.
3. Erneut im Dashboard anmelden. Die authentifizierten Endpunkte `/beagle-api/api/v1/health`, `/beagle-api/api/v1/vms` und `/beagle-api/api/v1/virtualization/overview` aufrufen. Health-Warnungen lesen und VM-UUID und Daten mit der Vorprüfung vergleichen.
4. Eine Kundenfunktion prüfen, etwa eine Gastanmeldung oder eine Desktopverbindung. Bei einer Abweichung die betroffenen Schreibzugriffe anhalten und den gesicherten Stand heranziehen. [Rollback](rollback.md)

## Abnahme am 12. Dezember 2026

| Prüfung | Beobachtung auf dem Testhost |
| --- | --- |
| Ausgangspunkt | Stable 8.3.19, Commit `bfe9550f6443bc4b09e8cf1605cec3bcfb18223f` |
| Ziel | Rolling 8.3.20, Commit `76f0582df24e7442a0f1811491808409b676b464` |
| Updater | `updating / start_update`, anschließend `healthy / updated_artifact_refresh_started` |
| Anmeldung nach dem Update | Login erfolgreich. Health, Inventar und Virtualisierungsübersicht lieferten jeweils HTTP 200. |
| Bestehender Gast | VM 298 behielt ihre Libvirt-UUID `8f66edf5-2b0e-45bb-b463-245ef78f3a7f` und den SHA-256-Wert der gestoppten Disk `737707f4ed989e221731b550b0743601bc9ec76fd7d508cb031e90453d271eea`. Chrome zeigte den bestehenden Gast nach erneuter Anmeldung. |
