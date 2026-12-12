# Runbook — Installation

Am 12. Dezember 2026 wurde der unveränderte ISO-Kandidat 8.3.21 auf eine leere UEFI-Platte installiert. Der erste Start, das Onboarding, die Anmeldung in Chrome und vier geschützte API-Endpunkte wurden geprüft. [Installationsprotokoll](server-iso-abnahme-2026-12-12.md)

Ziel: Frischer Beagle-OS-Host (bare metal oder Hetzner Cloud/Dedicated) ist nach
Abarbeitung dieser Schritte mit allen Default-Diensten erreichbar und passiert
`scripts/check-beagle-host.sh`.

## 1. Voraussetzungen

- [ ] Hardware-Profil ueberprueft (CPU mit VT-x/AMD-V, mind. 16 GB RAM, IOMMU bei GPU-Plaenen)
- [ ] Netzwerk-Plan (statische IP oder DHCP, DNS, optional VLAN)
- [ ] Hostname + FQDN festgelegt
- [ ] TLS-Strategie: Let's Encrypt vs. eigene CA vs. self-signed
- [ ] Admin-Credentials sicher abgelegt (Vault/Passwortmanager — **nie** in Repo)

## 2. Installations-Pfade

| Pfad | Verwendung | Skript |
|---|---|---|
| Bare-Metal-ISO (USB) | Eigene Hardware, On-Prem | `scripts/build-server-installer.sh` → ISO → boot |
| Hetzner installimage | Hetzner Dedicated | `scripts/build-server-installimage.sh` → Tarball → installimage |
| Hetzner Cloud | Hetzner Cloud-Server (Ubuntu base) | siehe [`../deployment/hetzner-installimage.md`](../deployment/hetzner-installimage.md) |

## 3. Schritte (Bare-Metal-ISO)

1. ISO bauen oder Release-ISO herunterladen + SHA256SUMS pruefen.
2. USB-Stick beschreiben (`dd` oder Etcher).
3. Host booten, im TUI Sprache/Tastatur/Disk/Netzwerk waehlen.
4. Erst-Boot abwarten (`firstboot.service` schliesst Provisionierung ab).
5. Im Browser `https://<host>/` oeffnen, Onboarding-Workflow durchlaufen.
6. Admin-Account anlegen, MFA empfohlen.
7. Nach Abschluss der Medienerstellung `scripts/check-beagle-host.sh` lokal
   ausführen. Die Prüfung kontrolliert die vom Dashboard angebotenen
   Downloads, die vier USB-Skripte, deren Größen und die Prüfsummen aus
   `SHA256SUMS`. Bei einer lokalen ISO vergleicht der Check beide
   Live-Manifeste und liest Kernel, Initramfs und SquashFS einzeln zurück.
   Fehlende, mehrfache oder unerwartete Einträge verhindern die Freigabe.

Bei lokaler Bereitstellung meldet der Host eine nicht erreichbare
Ersatzquelle als `WARN standby mirror unavailable`. Für die Freigabe
des öffentlichen Downloads prüft `scripts/check-beagle-host.sh
--require-public-mirror` zusätzlich dessen Erreichbarkeit als Pflicht.
Ist das Dashboard auf das externe ISO angewiesen, scheitert bereits die
normale Hostprüfung bei Ausfall der Quelle. Die Prüfung des externen
Servers kontrolliert die HTTP-Antwort. Die vollständige Bootprüfung ist
im [Thinclient-Protokoll](thinclient-abnahme-2026-12-12.md) beschrieben.

## 4. Smoke-Tests nach Installation

- [ ] `https://<host>/healthz` antwortet `200`
- [ ] Login funktioniert, Dashboard laedt ohne Console-Fehler
- [ ] `virsh list --all` (auf dem Host) zeigt erwartete Default-VMs
- [ ] `systemctl status beagle-control-plane.service` = `active (running)`
- [ ] TLS-Zertifikat gueltig + alle 7 Security-Header gesetzt (`curl -sI https://<host>/ | grep -iE 'strict-transport|content-security-policy|x-frame|x-content-type|referrer|permissions-policy|cross-origin'`)

## 5. Rollback

Bei Fehlschlag siehe [`rollback.md`](rollback.md).

## 6. Befund-Felder

- Datum:
- Operator:
- Host:
- Installations-Pfad:
- Dauer:
- Beobachtete Probleme:
- Eingetragen in `checklists/05-release-operations.md`:

## 7. Reproduzierbarer R1-Evidence-Export (Clean-Install)

Nach einem realen Clean-Install auf Zielhost den Nachweis immer ueber das
Repo-Skript sammeln:

```bash
scripts/ops/collect-r1-clean-install-evidence.sh <host>
```

Beispiele:

```bash
scripts/ops/collect-r1-clean-install-evidence.sh srv1.beagle-os.com
scripts/ops/collect-r1-clean-install-evidence.sh srv2.beagle-os.com
```

Fuer einen harten PASS/FAIL-Gate-Check (CI-/Operator-Wrapper) nutzen:

```bash
scripts/test-r1-clean-install-evidence.sh <host> [expected_version]
```

Output:

- `docs/runbooks/evidence/r1-clean-install/<timestamp>_<host>.log`
- `docs/runbooks/evidence/r1-clean-install/<timestamp>_<host>.json`

Abnahmekriterium fuer diesen Schritt:

- `ssh_exit_code=0`
- `check_beagle_host_ok=true`
- `remote_version` gesetzt und mit Release-Zielversion konsistent

## Rechte im gemieteten Ubuntu-Desktop

Beim Anlegen einer VM wählt der Betreiber im Provisionierungsformular die **Rechte im Mietdesktop**. Die API nimmt dafür das Feld `guest_access` entgegen.

| Auswahl | Wert in der API | Rechte des Kunden |
| --- | --- | --- |
| Verwaltetes Benutzerkonto | `managed` (Standard) | Eigene Dateien, Desktop, Audio und freigegebene Geräte. Der Betreiber verwaltet die Systempakete. |
| Volles sudo in dieser VM | `vm-admin` | Der Kunde kann mit seinem Gastpasswort Root in seinem Gastbetriebssystem werden. |

Die Auswahl gilt ab der ersten Anmeldung. Das Provisionierungsprotokoll hält sie für jede neu angelegte VM fest. Der Betreiber wartet diese Desktops über den Gastagenten. In Bestandsinstallationen kann der Betreiber die tatsächlich wirksamen Rechte mit `id <Gastbenutzer>` und `sudo -l -U <Gastbenutzer>` in der jeweiligen VM prüfen. Ein früher gewährter Root-Zugang lässt sich durch das Entfernen einer Gruppenmitgliedschaft allein nicht zuverlässig zurücknehmen. Für den Wechsel eines solchen Desktops in den verwalteten Betrieb empfiehlt sich eine frische VM mit Übernahme der Kundendaten.

Neu provisionierte Mietdesktops erhalten ihre NetBridge-Ziele vom Manager beim Check-in. Der Manager ordnet die WireGuard-Adresse des registrierten Thin Clients der VM zu. In einer VM ohne zugeordneten Client bleibt die Druckerliste der NetBridge leer. Eine bestehende, von Hand gepflegte Agentenliste behält ihre Einstellung. Für die automatische Pflege setzt die Provisionierung `BEAGLE_NETBRIDGE_MANAGED=1` in `/etc/beagle/netbridge.env`.

## Den Mietdesktop am Thin Client benutzen

Das zur eigenen VM gehörende Installationsmedium kommt aus dem Beagle-Portal. Beim ersten Start brauchen Thin Client und VM eine Internetverbindung. Bei einer WLAN-Verbindung das Netz im Netzwerkmenü auswählen. Der Thin Client meldet sich mit dem mitgelieferten Profil an und öffnet den zugeordneten Desktop. Beim nächsten Start verwendet er dieselbe Zuordnung.

Im VM-Desktop zeigt **Beagle Thinclient Verwaltung** die Verbindung und die verfügbaren Geräte. Das Profil **Automatisch** ist für wechselnde Verbindungen vorgesehen. Für den geprüften kabelgebundenen Anschluss bietet **Flüssig** 1080p mit 60 Bildern/s. Ein neues Profil speichern und anschließend **Stream neu verbinden** wählen. Bereits geöffnete Programme bleiben in der VM. Die Schaltfläche kann die Verbindung auch nach Ende eines Netzengpasses neu bewerten.

Ein im lokalen Netz gefundener IPP-Drucker erscheint über NetBridge in der Druckerauswahl der VM. Einen USB-Adapter am Thin Client einstecken und in der Geräteverwaltung freigeben, falls er noch nicht automatisch verbunden ist. Für das Mikrofon die Thin-Client-Quelle in den Audioeinstellungen der VM auswählen. Welche Kombinationen am realen Gerät geprüft wurden, steht im [Abnahmeprotokoll](../../STREAMING-VERIFICATION.md).

### Druckpfad prüfen

Die VM zeigt mit `LC_ALL=C lpstat -p` die verwaltete CUPS-Warteschlange und
mit `LC_ALL=C lpstat -v` deren Geräte-URI. Für eine IPP-Warteschlange lässt
sich der Weg bis zum Drucker prüfen, ohne Papier zu verbrauchen.

```bash
ipptool -tv '<Geräte-URI aus lpstat -v>' /usr/share/cups/ipptool/get-printer-attributes.test
```

Entscheidend ist eine IPP-Antwort mit Druckerattributen. Eine angenommene
TCP-Verbindung oder ein CUPS-Status „idle“ reicht dafür nicht aus. Bei einem
Timeout dieselbe Abfrage im lokalen Netz direkt an der angekündigten
Druckeradresse wiederholen. Bereits konfigurierte Treiber und angehaltene
Aufträge bleiben bei einer vorübergehenden Verbindungsstörung erhalten.

Am 12. Dezember 2026 lieferte ein IPP-Testdrucker in einem isolierten
Netzwerk über den Beagle-NetBridge-Proxy die Druckerattribute und bestätigte
`Validate-Job`. Ein eingereichtes PDF mit 31.694 Bytes lag bytegleich im
Spool des Testdruckers. Die SHA-256-Prüfsumme war
`4b61d9d78631da8032f500b9ad255d72ec4a8d0260499ea09b2a9d721f2c58a3`.
