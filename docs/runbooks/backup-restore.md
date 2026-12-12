# Backup und Wiederherstellung eines Desktops

Die Abnahme am 12. Dezember 2026 umfasste ein Backup der gestoppten VM 296, die Übertragung auf einen zweiten Host, den Vergleich der Disk-Prüfsumme und den Start des wiederhergestellten Gasts. Für die Wiederherstellung eines vollständigen Hosts gibt es einen getrennten Versuch mit Hostdisk und EFI-Variablen. [Mehrhost-Abnahme](mehrhost-abnahme-2026-12-12.md) · [Host-Rollback](rollback.md)

## Sicherungsumfang feststellen

Das VM-Backup sammelt die lesbaren Dateien unter `/etc/beagle`, die auffindbare Libvirt-Definition und die zugeordneten lokalen Gastdisks. Die API weist die tatsächlich archivierten Pfade aus. Prüfen, ob alle benötigten Disks, externe Volumes, eine mögliche qcow2-Backing-Chain und die EFI-Variablen enthalten bzw. separat gesichert sind. Ein vollständiger Host-Restore benötigt zusätzlich den Kontrollzustand, Audit-Historie, Secrets, Zertifikate und alle genutzten Storage-Pools. Archive mit Hostkonfiguration entsprechend geschützt aufbewahren.

## VM über Dashboard oder API sichern

1. Im Bereich **Backups** die VM-ID und das konfigurierte Ziel prüfen. Die API für die VM-Richtlinie ist `/beagle-api/api/v1/backups/policies/vms/<vmid>`. Unterstützte Ziele sind lokaler Storage, NFS und S3. Für einen prüfbaren, konsistenten Stand den Gast geordnet herunterfahren.
2. Das Backup auslösen. Über die authentifizierte API an `POST /beagle-api/api/v1/backups/run` zum Beispiel `{"scope_type":"vm","scope_id":"296"}` senden. Für eine neue Sicherung einen neuen Idempotenzschlüssel verwenden. Bei einer Wiederholung derselben Anfrage denselben Schlüssel senden.
3. Bei HTTP 202 den Auftrag über `GET /beagle-api/api/v1/jobs/<job_id>` verfolgen. Unter `GET /beagle-api/api/v1/backups/jobs?scope_type=vm&scope_id=296` das passende Backup mit `status: success` suchen. Seine `job_id` (Backup-ID), `archive` und `archive_sha256` festhalten. Die Jobqueue vergibt eine eigene ID. Der separate Endpunkt `/backups/snapshots` listet die auf dem Ziel gespeicherten Archivnamen.
4. Über `GET /beagle-api/api/v1/backups/<backup-id>/files` die enthaltenen Dateien prüfen. Die unveränderte Prüfsumme getrennt von der Archivkopie aufbewahren.

## Auf demselben Host prüfen

Mit `POST /beagle-api/api/v1/backups/<backup-id>/restore` und dem JSON-Body `{}` in das Wiederherstellungsverzeichnis extrahieren. Standardmäßig liegt es unter `/var/restores/beagle/<backup-id>/`. Die Antwort enthält `restored_to` und `files_count`. Bei einem aktuellen Snapshot vergleicht der Dienst vor der Extraktion die archivierte SHA-256-Prüfsumme. Ein Backup mit älterem Metadatensatz ohne Prüfsumme lässt sich wiederherstellen und meldet `integrity_verified: false`. In diesem Fall einen separat aufbewahrten Hash vergleichen.

Für eine einzelne Datei zunächst den exakten Pfad aus der Dateiliste auswählen. `GET /beagle-api/api/v1/backups/<backup-id>/files?path=<URL-kodierter-Pfad>` liefert ihren Inhalt. Das Zielsystem nach der Wiederherstellung gesondert starten und prüfen.

## Auf einem zweiten Host prüfen

Das mitgelieferte Skript übernimmt die Sicherung über die API sowie Transfer, Integritätsvergleich und Extraktion auf einem separaten Testpfad. `--boot-check-cmd` ergänzt einen zur VM passenden Boot-Test. Die Quell-VM muss während des Disk-Vergleichs ausgeschaltet bleiben.

```sh
bash scripts/test-vm-disk-backup-restore-cross-host-smoke.sh \
  --src-host <quellhost> --dst-host <zielhost> --vmid <vmid> \
  --api-url <manager-api> --dst-restore-dir <neues-testverzeichnis>
```

Der geprüfte Gast erreichte auf dem Ziel den seriellen Login-Prompt. Der Hash lautete auf beiden Hosts `7d6355852aeb6dbcd191bcda7cd74f1536cfe5cbf8a10495a7283a8396e4b75b`. [Protokoll](mehrhost-abnahme-2026-12-12.md)

Am 12. Dezember lieferte der Einzeldatei-Download der ausgeschalteten VM 298 alle 51.314.688 Byte ihrer qcow2-Disk. SHA-256 der Quelldisk, des Downloads und der extrahierten Datei war jeweils `a4b3605d62781f5f00ad4d28e136bcc837f0863b38b30591b260da0afa78688f`. Auch die Wiederherstellung ins Standardverzeichnis gelang. Der aktuelle Dienst prüfte den SHA-256-Wert des Archivs vor der Extraktion und listete die zwölf unterschiedlichen Pfade des vorhandenen Backups mit korrekter Diskgröße.

## Fehlende VM oder unvollständiges Archiv

Die frühere Version meldete eine Sicherung der nicht vorhandenen Test-VM
987123 als erfolgreich. Das Archiv enthielt 24 Einträge und keine Gastdisk.
Der aktuelle Dienst verlangt für jede von Libvirt aufgeführte Gastdisk eine
lesbare lokale Datei. Bei einer fehlenden oder nicht unterstützten Disk
meldet der Auftrag einen Fehler. Abgebrochene TAR-Ausgaben bleiben außerhalb
der Snapshotliste. Bei einem inkrementellen Backup bleibt die letzte
erfolgreiche TAR-Baseline für den nächsten Versuch erhalten.

Auf dem installierten Testhost erzeugte der Gegenversuch für dieselbe
nicht vorhandene VM kein Archiv. Für VM 298 exportierte der Dienst die
rootgeschützte Domain-Definition über Libvirt. Nach der Wiederherstellung
entsprachen ihre UUID und die Prüfsumme der Gastdisk dem Original.

## Sicherungsziel wechseln

Lokale und auf NFS angelegte Archive lassen sich nach einer Umstellung der
Richtlinie weiterhin über ihre ursprüngliche Job-ID lesen. Für ein S3-Archiv
müssen Bucket, Präfix und Endpunkt der ursprünglichen Sicherung eingestellt
und die passenden Zugangsdaten verfügbar sein. Neue S3-Jobs speichern die
Zieladresse ohne Zugangsdaten. Die Prüfung lehnt eine abweichende Adresse ab.

## Replikation über den Webproxy

Beim Test lieferte Nginx für einen 2-MiB-Upload zunächst HTTP 413.
Die beiden Adressen `/api/v1/backups/ingest` und
`/beagle-api/api/v1/backups/ingest` akzeptieren jetzt authentifizierte
Archive bis 10 GiB. Der Sender liest die Datei blockweise. Der Empfänger
prüft die Länge und berechnet SHA-256 während des Schreibens. Der Job
wird erst nach erfolgreicher Prüfung sichtbar. Bei einem wiederholten
Transfer desselben Auftrags liefert der Empfänger dieselbe Job-ID.

Ein separater Sender übertrug ein 8.390.186 Byte langes Archiv per HTTPS
an den per ISO installierten Testhost. Beide URL-Pfade lieferten dieselbe
Job-ID. Der anschließende Einzeldatei-Download enthielt alle 8.388.608
Quellbytes mit SHA-256
`d68a05f3f35c4fc4bfa6893aa1c474759f4e09db032f86d07daf9a2a2bf36b94`.
Ein weiterer Upload mit falscher Prüfsumme erhielt HTTP 400. Beide
Transfers und der Fehlversuch hinterließen genau einen erfolgreich
replizierten Job.
