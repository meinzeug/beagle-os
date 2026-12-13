# Validation Matrix

Stand 12. Dezember 2026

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
| Clean-Install aus Release-ISO | Unveränderter Kandidat 8.3.21 auf leerer Platte, automatischer Neustart und erste Anmeldung in Chrome | Kandidat bestanden. Die öffentliche Stable-ISO 8.3.19 braucht Ersatz. [Protokoll und Screenshot](../runbooks/server-iso-abnahme-2026-12-12.md) |
| Host-Health gruen | `scripts/check-beagle-host.sh` | [Neuinstallation](../runbooks/server-iso-abnahme-2026-12-12.md) mit 40 erfolgreichen Prüfungen und zwei Warnungen für den unveröffentlichten Ersatzdownload. Auf srv1 bestanden alle 43 Prüfungen einschließlich öffentlichem Spiegel. |
| VM-Erstellung ueber WebUI | Frische Test-VM | Chrome erstellte VM 298 nach dem Löschen erneut und prüfte den Medienjob vor HTTP 201. [Abnahme](../runbooks/server-iso-abnahme-2026-12-12.md) |
| VM-Lebenszyklus mit Snapshots | API, Libvirt und qcow2 | [Neun Live-Tests](../runbooks/server-iso-abnahme-2026-12-12.md) auf isoliertem Host bestanden. Einzelnen Snapshot und VM mit verbleibendem Snapshot gelöscht, gemeinsame Installations-ISO erhalten. |
| Firstboot/Callback/Reboot | Provisioning-State + Guest-Journal | [VM 299](../runbooks/server-iso-abnahme-2026-12-12.md) aus unverändertem Kandidaten auf leerer Platte. Sechs Fortschrittsmeldungen, Abschluss mit HTTP 200, beide Bestätigungsdateien und automatischer Neustart ohne Eingriff am 13. Dezember. |
| Desktop-Login | noVNC oder Stream | Plasma mit Tastatur und Maus in Chrome bedient. Nach der Reparatur auf VM 299 liefen [KCalc](../runbooks/evidence/r1-clean-install/2026-12-13/rechner-301.png) und [Thunderbird](../runbooks/evidence/r1-clean-install/2026-12-13/mail-301.png) auf der frisch installierten VM 301 ohne Profil- oder Paketnacharbeit. [Erststart und Dienstprüfung](../runbooks/server-iso-abnahme-2026-12-12.md) |
| Thinclient-Live-USB | echter Boot + IP + Enrollment | [Virtuelle USB-Medien auf Hetzner](../runbooks/thinclient-abnahme-2026-12-12.md) mit BIOS und UEFI, DHCP, Registrierung, gebundener Synchronisierung und X11 bestanden. Unter Windows mit DiskPart erstellte Live- und Installationssticks starteten mit BIOS und UEFI. Physischer Stick offen. |
| BeagleStream | sichtbarer Desktop ueber Broker/WireGuard | PASS live mehrfach: 2026-05-07 Baseline, 2026-05-28/29 VM100 + TC `192.168.178.30`; am 2026-12-12 alle 96 Farbwechsel auf dem physischen Thinclient empfangen ([Messung](../runbooks/thinclient-abnahme-2026-12-12.md)). Kaltstart mit frischem Payload bleibt als D2-Gate offen |
| Backup/Restore Single-Host | Restore-Protokoll | VM 298 im Standardpfad wiederhergestellt, Einzeldatei per API geladen, identische Disk-Prüfsummen. [Abnahme](../runbooks/backup-restore.md) |

## E2 - Zwei-Host Pilot

[Messwerte und Befunde vom 12. Dezember 2026](../runbooks/mehrhost-abnahme-2026-12-12.md)

| Check | Nachweis | Status |
|---|---|---|
| Cluster Join | Zwei unabhängige Mitglieder, gegenseitiger mTLS-RPC | bestanden auf zwei Cloud-Hosts |
| Maintenance/Drain | Job-Log + Audit | laufende VM 297 auf zweiten Cloud-Host umgezogen, Neustartauftrag am Ziel und Wartungsende im Browser geprüft. [Abnahme](../runbooks/mehrhost-abnahme-2026-12-12.md) |
| HA/Fencing | kontrollierter Ausfalltest | Dienst- und Hostausfall erkannt, automatisches Fencing offen |
| Session-Handover | Stream bleibt nutzbar oder reconnectet kontrolliert | [Automatischer Wiederaufbau samt dekodiertem Bild](../runbooks/mehrhost-abnahme-2026-12-12.md#bildübertragung-nach-live-migration-am-13-dezember) im lokalen KVM-Test. [Drei aufeinanderfolgende Wechsel](../runbooks/mehrhost-abnahme-2026-12-12.md#wiederholte-wechsel-derselben-sitzung) mit 39/39 erkannten Farbmustern. Gemeinsamer WAN-Test auf zwei physischen Hosts offen |
| WireGuard-Latenz | Messprotokoll direct vs tunnel | gemessen, Latenzziele offen |
| Backup-Replica | Wiederherstellung auf frischem Host | Disk-Hash und Gast-Boot bestanden |

## E3 - Firmenangebot

| Check | Nachweis | Status |
|---|---|---|
| R3 Hardware | GPU/NVENC/VFIO-Reboot/vGPU-Entscheid | offen |
| externer Security-Review | Bericht + Nachfix-Protokoll | offen |
| Update von Vorversion | Protokoll + Rollbackpunkt | Stable 8.3.19 auf Rolling 8.3.20 mit bestehendem Gast geprüft. [Abnahme](../runbooks/update.md) |
| Rollback/Restore | erfolgreicher Rueckweg | Hostdisk und EFI-Variablen nach Gastverlust wiederhergestellt, Login und Gast-Boot geprüft. [Abnahme](../runbooks/rollback.md) |
| Runbooks validiert | Befund pro Runbook | Backup, Update und Rollback mit realen Daten geprüft. Weitere Betriebsabläufe sind offen. |
| Support-/Incident-Prozess | Kontakt, Severity, Eskalation | vorbereitet |

## E4 - Enterprise-Ausbau

| Check | Nachweis | Status |
|---|---|---|
| Multi-Tenant IAM im Kundenscope | OIDC/SAML/SCIM live mit Test-IdP | offen |
| Compliance-Export | Audit/PII/Retention in Pilotdaten | offen |
| WebRTC oder Native Protocol | Feature-Branch + E2E | offen |
| vGPU/MDEV | echte Lizenz/Hardware | offen |
| Mobile/Accessibility | Lighthouse + axe + Browser-Matrix | offen |
