# 05 — Release, Operations, Hardware-Abnahme, Pilot

**Scope**: Release-Gates R0..R4, Hardware-Abnahme, Runbooks, Operations, Pilotbetrieb.
**Quelle**: konsolidiert aus `docs/archive/gorelease/00..05`.

---

## R0 — Pre-Release Smoke (auf Test-VMs `rel1`/`rel2`)

- [x] Server-Installer-ISO baut reproduzierbar (`build-iso.yml`)
- [x] Installimage-Tarball baut reproduzierbar
- [x] `latest`-Release zeigt auf aktuelle Zielversion — Repo-Version `8.3.4`; GitHub/Public-Release-Pfad wurde am 2026-05-28 auf den aktuellen `latest`-Stand nachgezogen.
- [x] `8443` aus allen Pfaden entfernt
- [x] Public Download-Skripte ohne Admin-/Manager-Credentials (CI-Guard `security-secrets-check.yml`)

## R1 — Funktionale Abnahme auf Test-VMs

- [x] Login + Refresh + Logout browserseitig + per API
- [x] noVNC-/Console-Token TTL + Scope + Audit
- [x] Beagle Stream Server Stream-Prep unattended PASS auf VM100 (srv1)
- [x] Der unveränderte ISO-Kandidat 8.3.21 bootete nach der Installation allein von der leeren Testplatte. Chrome legte den Administrator an und öffnete die WebUI. [Protokoll und Screenshot](../runbooks/server-iso-abnahme-2026-12-12.md)
- [x] `scripts/check-beagle-host.sh` grün nach Clean-Install aus dem veröffentlichten Hetzner-Installimage 8.3.19. [Abnahme](../runbooks/mehrhost-abnahme-2026-12-12.md)
  - Reproduzierbarer Nachweis via `scripts/ops/collect-r1-clean-install-evidence.sh <host>` (Artefakte unter `docs/runbooks/evidence/r1-clean-install/`)
- [x] Dashboard, Settings, Updates, Downloads, Pools, Policies, IAM, Audit, Virtualization laden ohne `500` — `scripts/test-r1-dashboard-smoke.py` gegen `https://srv1.beagle-os.com/beagle-api` (8 Endpunkte, alle 200, 2026-04-30)
- [x] VM-Lifecycle aus WebUI + API: create, start, snapshot, reboot, delete — API-Smoke `scripts/test-vm-lifecycle-r1-smoke.py` gegen `https://srv1.beagle-os.com/beagle-api` PASS (create/start/snapshot/reboot/delete, Cleanup inklusive, 2026-04-30)
- [x] Löschen und Wiederverwenden einer VM-ID auf dem bestehenden `srv1` geprüft. VM198 wurde über das Dashboard entfernt und unter derselben ID neu angelegt. Beim Löschen der gestoppten libvirt-VM bestätigte der Browser auch eine um 25 Sekunden verzögerte Erfolgsantwort. [Abnahme vom 12. Dezember](../refactor/05-progress.md#2026-12-12--vm-id-nach-dem-löschen-wiederverwenden)
- [ ] Autoinstall + Firstboot-Service melden Completion selbststaendig
- [x] Backup einer echten VM-Disk → Restore auf zweitem Host → Hash-Match und Gast-Boot. [Abnahme](../runbooks/mehrhost-abnahme-2026-12-12.md)

## R2 — Pilot-fertig

- [ ] R1 vollstaendig gruen
- [ ] Mind. 1 Cluster-Smoke (Join + Drain + Failover) auf 2-Node-Hardware
- [ ] HA-Manager + Fencing auf Hardware (kein Mock)
- [ ] Session-Handover live zwischen 2 Nodes
- [x] WireGuard und nativen Desktopstream auf zwei Cloud-Hosts direkt und im Tunnel gemessen. Die engen Mehrlatenzziele bleiben offen. [Messwerte](../runbooks/mehrhost-abnahme-2026-12-12.md#nativer-desktopstream-und-latenz)

## R3 — Hardware-Abnahme (Bare-Metal + GPU)

- [x] GPU-Server bei Hetzner gebucht, IOMMU/VFIO/libvirt verifiziert — srv2 GTX 1080 + Audiofunktion an `vfio-pci`, libvirt/API-Inventar vorhanden (2026-05-02 Docs-Triage)
- [x] GPU-Inventory: Karte, Treiber, IOMMU-Gruppe, Passthrough-Faehigkeit korrekt — `PLAN12_GPU_SMOKE=PASS`, Status bewusst `not-isolatable` wegen IOMMU-Gruppe mit Root Port (2026-05-02)
- [x] Passthrough-VM sieht GPU + Audio — transienter `beagle-gpu-smoke` sah `10de:1b80` + `10de:10f0` im Gast (srv2, dokumentiert 2026-04-27)
- [ ] NVENC-/Streaming-Pfad mit echter Session, Latenz-Messwerten
- [ ] Reboot-Proof: VFIO-Konfiguration ueberlebt Host-Reboot
- [x] Gaming-Pool blockiert sauber wenn keine GPU verfuegbar — `GPU_POOL_NO_GPU_SMOKE=PASS` auf srv1 (`pending-gpu`, allocation blocked, 2026-04-30)
- [ ] vGPU/MDEV nur als bestanden markieren wenn Hardware + Lizenz real vorliegen
- [ ] GPU-Server unmittelbar nach Abnahme gekuendigt (Kosten)

## R4 — Production-Ready (Enterprise)

- [ ] R3 vollstaendig gruen
- [ ] Externer Security-Review / Penetrationstest ohne kritische Findings
- [x] Frischer Host aus dem veröffentlichten Installimage 8.3.19 sowie separater Erstboot und Browser-Login mit dem ISO-Kandidaten 8.3.21. [Installimage](../runbooks/mehrhost-abnahme-2026-12-12.md) · [Server-ISO](../runbooks/server-iso-abnahme-2026-12-12.md)
- [x] Update von Stable 8.3.19 auf Rolling 8.3.20 über die Repo-Automatik. API, Gast-UUID und Disk-Hash nach dem Upgrade geprüft. [Update-Abnahme](../runbooks/update.md)
- [x] Hostdisk und EFI-Variablen auf Stable 8.3.19 zurückgesetzt. Gelöschter Gast mit ursprünglicher UUID, identischem Inhalt und funktionierendem Login-Prompt wiederhergestellt. [Rollback-Abnahme](../runbooks/rollback.md)
- [x] Pilot-Runbook fuer Kunden in `docs/runbooks/pilot.md` — Skelett mit Voraussetzungen, Onboarding, Tagesbetrieb, Erfolgskriterien und Produktionsuebergang vorhanden (2026-05-02)
- [x] Support-/Incident-Prozess in `docs/runbooks/incident-response.md` — Severity-Modell, Sofortmassnahmen, SEV-1-Pfade, Eskalation und Post-Mortem-Template vorhanden (2026-05-02)

## Operations + Runbooks

- [x] [`../runbooks/installation.md`](../runbooks/installation.md) — Installations-Runbook (Skelett, ungetestet)
- [x] [`../runbooks/update.md`](../runbooks/update.md) — Update-Runbook mit geprüftem Stable-zu-Rolling-Upgrade
- [x] [`../runbooks/rollback.md`](../runbooks/rollback.md) — Rollback-Runbook mit geprüftem Host- und Gast-Restore
- [x] [`../runbooks/backup-restore.md`](../runbooks/backup-restore.md) — Backup und Restore mit geprüftem Einzeldatei-Download und Wiederherstellung auf einem zweiten Host
- [x] [`../runbooks/incident-response.md`](../runbooks/incident-response.md) — Incident-Response-Runbook (Skelett, ungetestet)
- [x] [`../runbooks/pilot.md`](../runbooks/pilot.md) — Pilot-Runbook fuer Kunden (Skelett, ungetestet)
- [x] Mind. 1 Runbook auf realer Hardware validiert (Befund eingetragen) — `check-beagle-health.sh` 11/11 PASS auf srv1 live (2026-04-30)
- [x] Notfallzugriff ohne Klartext-Secrets in Dokumenten — `docs/runbooks/maintenance-windows.md` Abschnitt 4: Break-Glass via verschluesseltem Passwort-Manager dokumentiert (2026-04-30)
- [x] Wartungsfenster + Supportzeiten definiert — `docs/runbooks/maintenance-windows.md` erstellt (Di 02-04 Uhr, SLA-Tabelle, Kommunikationstemplate, 2026-04-30)

## Monitoring + Alerting

- [x] Control-Plane-Health-Endpoint liefert + alerted (R3) — `HEALTH_ENDPOINT_SMOKE=PASS` auf srv1 (2026-04-30, ok=true)
- [x] nginx/TLS-Health — `check-beagle-health.sh` PASS: nginx active, TLS cert valid 89 days, (2026-04-30)
- [x] Disk-/Storage-Fuellstand-Alert — `check-beagle-health.sh` PASS: /var/lib/beagle=1%, /var/lib/libvirt/images=33%, /=33% (threshold 80%, 2026-04-30)
- [x] VM-/Session-/Stream-Health — `check-beagle-health.sh` erw.: virsh VM-health, sessions-API-alive, beagle-stream-server-service (11/11 PASS, 2026-04-30)
- [x] Backup-Erfolg + Restore-Alter — `check-beagle-health.sh` erw.: backup_age-Check in `BACKUP_DIR` (Threshold konfigurierbar, 2026-04-30)
- [x] Webhook oder E-Mail fuer kritische Alerts — `check-beagle-health.sh`: `--webhook-url` Flag + `$BEAGLE_ALERT_WEBHOOK_URL` Env; POST JSON bei FAIL (2026-04-30)

## Compliance + Datenschutz

- [x] Datenarten dokumentiert (Nutzer, Sessions, Audit, Stream-Health, Endpoint-HW) — `docs/runbooks/data-retention.md` (2026-04-30)
- [x] Retention-Regeln definiert — `docs/runbooks/data-retention.md` Kapitel 2 (2026-04-30)
- [x] Audit-Export fuer Administratoren produktiv — `scripts/test-audit-export-smoke.py` PASS: 474 events, export-targets 3, PII-Redaction OK (srv1, 2026-04-30)
- [x] PII-/Secret-Redaction validiert — `docs/runbooks/data-retention.md` Kapitel 3 (2026-04-30)
- [x] Auftragsverarbeitung/DSGVO-Hinweise fuer Pilotkunden vorbereitet — `docs/runbooks/dsgvo-avv-pilot.md` erstellt (TOMs, AVV-Pflicht, Betroffenenrechte, VVT-Vorlage, 2026-04-30)
