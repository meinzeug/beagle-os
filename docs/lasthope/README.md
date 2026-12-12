# Beagle OS LastHope Enterprise Plan

Prüfstand vom 12. Dezember 2026. Das Repository führt Version 8.3.20. Der zuletzt geprüfte öffentliche Stable-Stand ist 8.3.19.

Dieses Verzeichnis ist der endgueltige Enterprise-GA-Plan fuer Beagle OS.
Es ersetzt nicht die operativen Detail-Checklisten unter `docs/checklists/`.
Es fasst sie zu einem verkaufbaren Produktpfad zusammen: Was muss noch fertig
werden, bevor Beagle OS Firmen angeboten werden kann?

## Produktziel

Beagle OS Enterprise ist eine eigenstaendige On-Prem Desktop-Virtualisierungs-
und Streaming-Plattform auf KVM/libvirt-Basis.

Das verkaufbare Zielbild:

- Bare-Metal-Installation ohne manuelle Hotfixes
- Beagle Web Console als einzige Operator-Oberflaeche
- KVM/libvirt ohne Proxmox-Abhaengigkeit
- BeagleStream Server/Client statt manuellem Beagle Stream Server/Beagle Stream Client-Pairing
- WireGuard-geschuetzte Thinclient- und Stream-Pfade
- mandantenfaehige Auth/RBAC/IAM-Basis
- Backup, Restore, Audit, Monitoring und Incident-Prozess
- reproduzierbare Releases, Updates und Rollbacks
- getestete Runbooks und belastbare Support-Unterlagen

## Aktueller Zustand

Der Code ist bereits weit ueber einen Prototyp hinaus. Viele Enterprise-Bloecke
sind implementiert und teils auf `srv1`/`srv2` live validiert:

- Control Plane, Web Console, Auth/RBAC, Audit und Session-Handling
- KVM/libvirt-Provider, VM-Lifecycle, Storage-Abstraktion, Cluster-Surface
- BeagleStream Phase A in Forks und Beagle-OS-Integration vorbereitet
- Thinclient OS, Enrollment, WireGuard, Endpoint Reporting, Self-Heal
- Update-/Release-Automation, Artefakt-Builds und Public-Mirror-Pfad
- Observability, Health-Checks, strukturierte Logs und CI-Gates

Am 12. Dezember bootete eine auf einem zweiten Host wiederhergestellte VM mit
identischer Disk-Prüfsumme. Ein separater Test stellte nach einem Upgrade
den ursprünglichen Host, das Administratorkonto und den gelöschten Gast
gemeinsam wieder her. [Backup und Restore](../runbooks/backup-restore.md) ·
[Host-Rollback](../runbooks/rollback.md)

Zwei Cloud-Hosts übernahmen dieselbe VM im laufenden Betrieb mit lokaler
Platte und im ausgeschalteten Zustand mit geprüftem NFS-Speicher. Beide
Control Planes führten den Eigentümer nach dem Umzug korrekt. Der
Wartungsmodus mit Neustart auf dem Ziel wurde ebenfalls geprüft.
[Mehrhost-Abnahme](../runbooks/mehrhost-abnahme-2026-12-12.md)

Noch nicht Enterprise-GA:

- Der unveränderte Server-ISO-Kandidat 8.3.21 bestand Installation, Erstboot und Login. Die öffentliche Stable-ISO 8.3.19 braucht ein neues Release. [Installationsprotokoll](../runbooks/server-iso-abnahme-2026-12-12.md)
- `vm100` ist als Live-Pfad wiederholt validiert; neue VMs muessen Firstboot, Reboot, Desktop und Stream noch reproduzierbar ohne Hotfix abschliessen
- BeagleStream ist auf TC/VM100 live nachgewiesen; der noch offene Gate-Beweis ist der Cold-Boot-/Fresh-Payload-Pfad ohne manuelle Hotpatches
- HA/Fencing/Storage/GPU brauchen weitere Hardware-Gates
- externer Security-Review/Pentest fehlt
- Runbooks sind vorhanden, aber noch nicht fuer alle kritischen Betriebsablaeufe live validiert

## Enterprise-Gates

| Gate | Ziel | Status | Verkaufbarkeit |
|---|---|---|---|
| E0 | Repo, CI, srv1 Runtime konsistent | weitgehend gruen | interne Entwicklung |
| E1 | Single-Host Pilot mit Clean-Install, VM, Thinclient, Backup | offen | technische Pilotkunden |
| E2 | Zwei-Host Pilot mit HA, Restore, Monitoring, Runbooks | offen | bezahlte Pilotphase |
| E3 | Security Review, Supportmodell, Update/Rollback, R3 Hardware | offen | Firmenangebot |
| E4 | Multi-Tenant, Compliance, GPU/vGPU, SLA-Betrieb | offen | Enterprise-Ausbau |

Beagle OS darf Firmen erst als produktionsnahes Angebot vorgestellt werden,
wenn mindestens E2 gruen ist. Fuer produktive Enterprise-Nutzung ist E3 Pflicht.

## Kanonische Detailquellen

| Bereich | Detailquelle |
|---|---|
| Plattform, HA, Storage, GPU, SDN | `docs/checklists/01-platform.md` |
| Streaming, Endpoint OS, Thinclient, Kiosk | `docs/checklists/02-streaming-endpoint.md` |
| Security, Auth, Audit, Compliance | `docs/checklists/03-security.md` |
| CI, Tests, Observability, Datenintegritaet, UX | `docs/checklists/04-quality-ci.md` |
| Release, Operations, Hardware, Pilot | `docs/checklists/05-release-operations.md` |
| BeagleStream Fork-Spezifikation | `fork.md` und `docs/archive/goenterprise/01-beagle-stream-client-vdi-protocol.md` |
| Security Restrisiken | `docs/refactor/11-security-findings.md` |

## Sofort-Reihenfolge

1. `vm100` neu provisionieren und bis Desktop/Stream-Endzustand ueberwachen.
2. BeagleStream-End-to-End mit echtem Thinclient aus frischem Payload ohne Hotpatch beweisen.
3. R1 Clean-Install aus Release-Artefakten auf leerem Host durchfuehren.
4. Backup einer echten VM-Disk auf zweitem/frischem Host restoren und Hash/Boot pruefen.
5. Runbooks fuer Installation, Update, Rollback, Backup, Incident live validieren.
6. R3 Hardware-Reste fahren: NVENC-Session, VFIO-Reboot-Proof, vGPU/MDEV nur mit echter Lizenz/Hardware.
7. Security-Reste schliessen: OIDC-JWKS, SCIM-Token-Rotation, Debug-Secret-Guard, externer Pentest.
8. UI-Reste schliessen: i18n-Restmodule, Mobile-Responsive, Lighthouse-Gates.

## Dokumente in diesem Verzeichnis

- `01-enterprise-gap-list.md` sammelt die offenen Pflichtluecken.
- `02-execution-order.md` ordnet die Arbeit in umsetzbare Wellen.
- `03-commercial-readiness.md` definiert, was vor Firmenangeboten stehen muss.
- `04-validation-matrix.md` beschreibt die Abnahme pro Gate.
- `05-diamond-plan.md` definiert den direkten Pfad zum durchbruchfaehigen
  Produktzustand mit Diamond-Gates D0..D7.
