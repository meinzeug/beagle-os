# Backup und Wiederherstellung eines Desktops

Die Abnahme am 12. Dezember 2026 umfasste ein Backup der gestoppten VM 296, die Übertragung auf einen zweiten Host, den Vergleich der Disk-Prüfsumme und den Start des wiederhergestellten Gasts. Für die Wiederherstellung eines vollständigen Hosts gibt es einen getrennten Versuch mit Hostdisk und EFI-Variablen. [Mehrhost-Abnahme](mehrhost-abnahme-2026-12-12.md) · [Host-Rollback](rollback.md)

## Sicherungsumfang feststellen

Das VM-Backup sammelt die lesbaren Dateien unter `/etc/beagle`, die auffindbare Libvirt-Definition und die zugeordneten lokalen Gastdisks. Die API weist die tatsächlich archivierten Pfade aus. Prüfen, ob alle benötigten Disks, externe Volumes, eine mögliche qcow2-Backing-Chain und die EFI-Variablen enthalten bzw. separat gesichert sind. Ein vollständiger Host-Restore benötigt zusätzlich den Kontrollzustand, Audit-Historie, Secrets, Zertifikate und alle genutzten Storage-Pools. Archive mit Hostkonfiguration entsprechend geschützt aufbewahren.

## VM über Dashboard oder API sichern

1. Im Bereich **Backups** die VM-ID und das konfigurierte Ziel prüfen. Die API für die VM-Richtlinie ist `/beagle-api/api/v1/backups/policies/vms/<vmid>`. Unterstützte Ziele sind lokaler Storage, NFS und S3. Für einen prüfbaren, konsistenten Stand den Gast geordnet herunterfahren.
2. Das Backup auslösen. Über die authentifizierte API an `POST /beagle-api/api/v1/backups/run` zum Beispiel `{"scope_type":"vm","scope_id":"296"}` senden. Für eine neue Sicherung einen neuen Idempotenzschlüssel verwenden. Bei einer Wiederholung derselben Anfrage denselben Schlüssel senden.
3. Bei HTTP 202 den Auftrag über `GET /beagle-api/api/v1/jobs/<job_id>` verfolgen. Unter `GET /beagle-api/api/v1/backups/snapshots?scope_type=vm&scope_id=296` den erfolgreichen Snapshot identifizieren. Die Snapshot-ID, den Archivnamen und `archive_sha256` festhalten. Die Jobqueue und das Backup verwenden eigene IDs.
4. Über `GET /beagle-api/api/v1/backups/<snapshot-id>/files` die enthaltenen Dateien prüfen. Die unveränderte Prüfsumme getrennt von der Archivkopie aufbewahren.

## Auf demselben Host prüfen

Mit `POST /beagle-api/api/v1/backups/<snapshot-id>/restore` und dem JSON-Body `{}` in das Wiederherstellungsverzeichnis extrahieren. Standardmäßig liegt es unter `/var/restores/beagle/<snapshot-id>/`. Die Antwort enthält `restored_to` und `files_count`. Bei einem aktuellen Snapshot vergleicht der Dienst vor der Extraktion die archivierte SHA-256-Prüfsumme. Ein Backup mit älterem Metadatensatz ohne Prüfsumme lässt sich wiederherstellen und meldet `integrity_verified: false`. In diesem Fall einen separat aufbewahrten Hash vergleichen.

Für eine einzelne Datei zunächst den exakten Pfad aus der Dateiliste auswählen. `GET /beagle-api/api/v1/backups/<snapshot-id>/files?path=<URL-kodierter-Pfad>` liefert ihren Inhalt. Das Zielsystem nach der Wiederherstellung gesondert starten und prüfen.

## Auf einem zweiten Host prüfen

Das mitgelieferte Skript übernimmt die Sicherung über die API sowie Transfer, Integritätsvergleich und Extraktion auf einem separaten Testpfad. `--boot-check-cmd` ergänzt einen zur VM passenden Boot-Test. Die Quell-VM muss während des Disk-Vergleichs ausgeschaltet bleiben.

```sh
bash scripts/test-vm-disk-backup-restore-cross-host-smoke.sh \
  --src-host <quellhost> --dst-host <zielhost> --vmid <vmid> \
  --api-url <manager-api> --dst-restore-dir <neues-testverzeichnis>
```

Der geprüfte Gast erreichte auf dem Ziel den seriellen Login-Prompt. Der Hash lautete auf beiden Hosts `7d6355852aeb6dbcd191bcda7cd74f1536cfe5cbf8a10495a7283a8396e4b75b`. [Protokoll](mehrhost-abnahme-2026-12-12.md)
