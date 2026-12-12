# Validation Matrix

Stand: 2026-05-29

Diese Matrix definiert, welche Nachweise in Repo, CI und Live-Umgebung stehen
muessen. Ein Gate ist erst gruen, wenn der Nachweis reproduzierbar ist.

## E0 - Interne Runtime-Konsistenz

| Check | Nachweis | Status |
|---|---|---|
| `main` ist lokal und remote synchron | `git status --short --branch` | offen je Lauf |
| CI fuer `main` gruen | GitHub Actions | offen je Lauf |
| `srv1` installiert denselben Commit | `/opt/beagle/.beagle-installed-commit` | offen je Lauf |
| Versionen konsistent | `VERSION`, WebUI, repo-status, download-status | offen je Lauf |
| Artefaktlauf nicht rot bei Duplicate-Start | `beagle-artifacts-refresh.service` | offen je Lauf |

## E1 - Single-Host Pilot

| Check | Nachweis | Status |
|---|---|---|
| Clean-Install aus Release-ISO | Installationsprotokoll + Screenshot/WebUI-Login + `scripts/test-r1-clean-install-evidence.sh <host> [expected_version]` | offen |
| Host-Health gruen | `scripts/check-beagle-host.sh` (im Evidence-Collector enthalten) | offen |
| VM-Erstellung ueber WebUI | `vm100` oder frische Test-VM | laufend |
| Firstboot/Callback/Reboot | Provisioning-State + Guest-Journal | offen |
| Desktop-Login | noVNC oder Stream | offen |
| Thinclient-Live-USB | echter Boot + IP + Enrollment | offen |
| BeagleStream | sichtbarer Desktop ueber Broker/WireGuard | PASS live mehrfach: 2026-05-07 Baseline, 2026-05-28/29 VM100 + TC `192.168.178.30`; cold-boot/fresh-payload ohne Hotpatch bleibt als D2-Gate offen |
| Backup/Restore Single-Host | Restore-Protokoll | offen |

## E2 - Zwei-Host Pilot

[Messwerte und Befunde vom 12. Dezember 2026](../runbooks/mehrhost-abnahme-2026-12-12.md)

| Check | Nachweis | Status |
|---|---|---|
| Cluster Join | Zwei unabhängige Mitglieder, gegenseitiger mTLS-RPC | bestanden auf zwei Cloud-Hosts |
| Maintenance/Drain | Job-Log + Audit | Leerlauf geprüft, Drain mit laufenden VMs offen |
| HA/Fencing | kontrollierter Ausfalltest | Dienst- und Hostausfall erkannt, automatisches Fencing offen |
| Session-Handover | Stream bleibt nutzbar oder reconnectet kontrolliert | Broker-Zielwechsel geprüft, Medienpfad beim Hostwechsel offen |
| WireGuard-Latenz | Messprotokoll direct vs tunnel | gemessen, Latenzziele offen |
| Backup-Replica | Wiederherstellung auf frischem Host | Disk-Hash und Gast-Boot bestanden |

## E3 - Firmenangebot

| Check | Nachweis | Status |
|---|---|---|
| R3 Hardware | GPU/NVENC/VFIO-Reboot/vGPU-Entscheid | offen |
| externer Security-Review | Bericht + Nachfix-Protokoll | offen |
| Update von Vorversion | Protokoll + Rollbackpunkt | offen |
| Rollback/Restore | erfolgreicher Rueckweg | offen |
| Runbooks validiert | Befund pro Runbook | offen |
| Support-/Incident-Prozess | Kontakt, Severity, Eskalation | vorbereitet |

## E4 - Enterprise-Ausbau

| Check | Nachweis | Status |
|---|---|---|
| Multi-Tenant IAM im Kundenscope | OIDC/SAML/SCIM live mit Test-IdP | offen |
| Compliance-Export | Audit/PII/Retention in Pilotdaten | offen |
| WebRTC oder Native Protocol | Feature-Branch + E2E | offen |
| vGPU/MDEV | echte Lizenz/Hardware | offen |
| Mobile/Accessibility | Lighthouse + axe + Browser-Matrix | offen |
