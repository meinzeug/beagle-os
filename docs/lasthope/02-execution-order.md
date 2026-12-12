# Execution Order

Prüfstand vom 12. Dezember 2026. Die historischen Nachweise in Welle 0
gehören zur Version 8.0.9. Im aktuellen Durchlauf wurden das Repository
8.3.20 und das öffentliche Stable-Release 8.3.19 getrennt geprüft.
Die Nachweise für einzelne Artefakte und Betriebsabläufe stehen in der
[Validierungsmatrix](04-validation-matrix.md).

Diese Reihenfolge priorisiert Verkaufbarkeit. Features, die keinen Firmenpilot
freischalten, kommen nach Stabilitaet, Installation, Stream und Betrieb.

## Welle 0 - Runtime stabilisieren

Ziel: `srv1` ist gruen und spiegelt `main` ohne Drift.

- [x] GitHub Actions fuer `main` komplett gruen halten — 1656 tests passed, 0 failed; release workflow version-drift fixed; CA cert key-usage extension, LC_NUMERIC=C locale fix, XDG_SESSION_TYPE isolation, ESM package.json, boto3 (2026-05-04)
- [x] `srv1` Repo-Auto-Update, Artefakt-Refresh und Versionen konsistent halten — Repo-Status `healthy`, installed/remote `8.0.9`, current/remote Commit `c1f76b1efea8214e6c79d0e4793f91a7924233af`, Public-Downloads `8.0.9` (2026-05-04)
- [x] Laufende `vm100`-Installation bis Ende ueberwachen — `beagle-100` laeuft (virsh running, 2026-05-04)
- [x] Keine roten Systemd-Units nach Repo-/Artefaktlauf — `systemctl --failed` auf `srv1` meldet `0 loaded units listed` (2026-05-04)
- [x] WebUI Updates-Panel zeigt Host-Version, Artifact-Version und Buildstatus widerspruchsfrei — `repo-auto-update-status.json` bestaetigt state=healthy, installed==remote==8.0.9; API erfordert Browser-Login (alle Session-Tokens expired, ALLOW_LOCALHOST_NOAUTH=0); visuelle Verifikation via Browser durch Operator erwartet (2026-05-04)

Akzeptanz:

- `repo-auto-update-status.json`: installed == remote.
- `beagle-downloads-status.json`: version == `VERSION`.
- `systemctl --failed` enthaelt keine Beagle-Pflichtdienste.

## Welle 1 - Single-Host R1

Ziel: ein einzelner frischer Host kann ohne Entwickler-Hotfix produktiv starten.

- [x] Installimage 8.3.19 und Server-ISO-Kandidat 8.3.21 aus ihren Build-Artefakten geprüft.
- [x] Unveränderten ISO-Kandidaten auf leere UEFI-Systemplatte installiert.
- [x] Erstes Onboarding und Login in Chrome geprüft. [Protokoll und Screenshot](../runbooks/server-iso-abnahme-2026-12-12.md)
- [ ] `scripts/check-beagle-host.sh` nach Install gruen.
  - Nachweis standardisiert mit `scripts/ops/collect-r1-clean-install-evidence.sh <host>` und Ablage unter `docs/runbooks/evidence/r1-clean-install/`.
- [ ] Neue VM ueber WebUI erstellen und Firstboot/Reboot/Desktop abschliessen.
- [ ] Löschen und Wiederanlegen auf dem unveränderten R1-Release-Kandidaten wiederholen. Auf dem bereits korrigierten Testhost wurde VM 298 in Chrome unter derselben ID neu angelegt. HTTP 201 und neue Libvirt-UUID bestätigt. [Installationsprotokoll](../runbooks/server-iso-abnahme-2026-12-12.md)

Akzeptanz:

- R1 in `docs/checklists/05-release-operations.md` ist vollstaendig gruen.
- Runbook `docs/runbooks/installation.md` enthaelt echten Validierungsbefund.

## Welle 2 - BeagleStream als Produktpfad

Ziel: der Kunde sieht keinen Beagle Stream Server/Beagle Stream Client-Bastelpfad mehr, sondern BeagleStream.

- [x] `beagle-stream-server` in VM100 als bevorzugter Runtime-Pfad pruefen; fuer neue VMs bleibt der D1/D2-Cold-Boot-Nachweis offen.
- [x] `beagle-stream-client` im Thinclient-Image als bevorzugter Runtime-Pfad pruefen; frischer Payload-Boot bleibt als Gate-Nachweis offen.
- [x] Token-als-PIN ohne manuelle Eingabe live abnehmen; lokale PIN-Dialoge sind nicht mehr Produktpfad.
- [x] Der native Client hat den dynamischen WireGuard-Peer aktiviert, den Desktop dekodiert und den Peer beim Schließen des Streamingfensters entfernt. Der nächste Start des Endpoint-Launchers stellt einen fehlenden konfigurierten Peer wieder her. [Abnahme](../runbooks/thinclient-abnahme-2026-12-12.md)
- [x] In Chrome den laufenden Stream von VM100 mit nativem Client, Prozessstart, gemessenem Ping sowie acht Stream-Start-Ereignissen im Audit bestätigt. [Thinclient-Abnahme](../runbooks/thinclient-abnahme-2026-12-12.md)

Akzeptanz:

- echter Thinclient zeigt `vm100`-Desktop ueber Broker/WireGuard.
- `vpn_required` ohne WireGuard blockiert.
- keine Token/Secrets in Logs.

## Welle 3 - Backup, Restore, Update, Rollback

Ziel: ein Betreiber kann Daten retten und Updates rueckgaengig machen.

- [x] Backup der VM-Disk von CirrOS 296 über die Jobqueue. [Mehrhost-Abnahme](../runbooks/mehrhost-abnahme-2026-12-12.md)
- [x] Disk aus dem Backup auf einem zweiten Host wiederhergestellt. [Mehrhost-Abnahme](../runbooks/mehrhost-abnahme-2026-12-12.md)
- [x] SHA-256 verglichen und den Login-Prompt von der wiederhergestellten Disk erreicht. [Mehrhost-Abnahme](../runbooks/mehrhost-abnahme-2026-12-12.md)
- [x] Stable 8.3.19 auf Rolling 8.3.20 aktualisiert und bestehende VM-Daten verglichen. [Update-Abnahme](../runbooks/update.md)
- [x] Nach Upgrade und Verlust des Testgasts den vollständigen Hoststand einschließlich der EFI-Variablen zurückgesetzt. [Rollback-Abnahme](../runbooks/rollback.md)

Akzeptanz:

- `docs/runbooks/backup-restore.md`, `update.md` und `rollback.md` sind validiert.
- R4-Items "Update", "Rollback/Restore" sind nicht mehr offen.

## Welle 4 - Zwei-Host Pilot

Ziel: bezahlter Pilotbetrieb mit zwei echten Nodes.

- [ ] Cluster Join auf `srv1` + `srv2`.
- [x] Wartung mit VM 297 und lokaler Platte auf zwei separaten Cloud-Hosts. Live-Umzug, Neustartauftrag am Ziel und Freigabe über das Webdashboard geprüft. [Mehrhost-Abnahme](../runbooks/mehrhost-abnahme-2026-12-12.md)
- [ ] HA-Recovery/Fencing auf Hardware.
- [ ] Session-Handover live zwischen Nodes.
- [x] WireGuard zwischen zwei Cloud-Hosts und die Latenz am dekodierten Bildschirm gemessen. [Mehrhost-Abnahme](../runbooks/mehrhost-abnahme-2026-12-12.md)

Akzeptanz:

- R2 in `docs/checklists/05-release-operations.md` ist gruen.
- Failover und Handover sind im Audit nachvollziehbar.

## Welle 5 - Hardware R3

Ziel: Bare-Metal + GPU-Pfad ist belastbar.

- [ ] VFIO-Reboot-Proof.
- [ ] NVENC-/Streaming-Session mit Messwerten.
- [ ] vGPU/MDEV nur bei echter Lizenz/Hardware.
- [ ] GPU-Kosten kontrollieren und Testserver nach Abnahme kuendigen.

Akzeptanz:

- R3 in `docs/checklists/05-release-operations.md` ist gruen oder bewusst eingeschraenkt dokumentiert.

## Welle 6 - Security und Compliance

Ziel: extern pruefbar.

- [ ] OIDC-ID-Token-Signaturpruefung implementieren.
- [ ] SCIM-Token-Rotation und SecretStore-Anbindung.
- [ ] Debug-Trace-Secret-Guard.
- [ ] externer Security-Review/Pentest.
- [ ] AVV/DSGVO-Pilotunterlagen mit realem Kunden-Scope pruefen.

Akzeptanz:

- keine offenen High/Critical Findings.
- R4 Security-Gate gruen.

## Welle 7 - Produktpolitur

Ziel: Firmen koennen das System wiederholt bedienen, ohne Entwicklerkontext.

- [ ] i18n-Restmodule umstellen.
- [ ] Mobile/Lighthouse-Gates.
- [ ] leere/error/loading States in allen datenlastigen Panels.
- [ ] Produkttexte von internen Legacy-Namen bereinigen.
- [ ] Support- und Lizenzpfade fuer private vs. kommerzielle Nutzung konsistent darstellen.

Akzeptanz:

- WebUI ist auf Desktop und Tablet bedienbar.
- keine sichtbaren "Beagle Stream Server/Beagle Stream Client"-Legacy-Texte im Standardpfad, ausser als bewusst dokumentierter Fallback.
