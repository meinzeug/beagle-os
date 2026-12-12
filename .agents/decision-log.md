# Decision Log

## 2026-06-01 - Initial autonomous agent framework

- Entscheidung: Einheitliche `.agents/`-Struktur eingefuehrt, damit autonome Runs reproduzierbar starten.
- Entscheidung: Policies eng an bestehende Workflows (`tests.yml`, `lint.yml`, Security + Copilot automerge) gekoppelt.
- Entscheidung: Baseline-CI-Entry (`.github/workflows/ci.yml`) wird als risikoarme erste Verbesserung eingefuehrt.
- Grund: Wiederholbare autonome Weiterentwicklung mit klaren Merge- und Sicherheitsgrenzen.

## 2026-06-01 - AGENTS root file strategy

- Entscheidung: `AGENTS.md` vollstaendig neu geschrieben gemaess expliziter User-Vorgabe.
- Grund: Die neue Agenten-Steuerung soll klar, dauerhaft und ohne Altlasten funktionieren.

## 2026-06-01 - Auto-merge setup handling

- Entscheidung: Bestehenden Copilot-Automerge-Pfad beibehalten und Owner-Schritte in `.agents/auto-merge-setup.md` explizit dokumentieren.
- Grund: Repo hat bereits konservative Automerge-Mechanik fuer `copilot/*`, aber allgemeiner Auto-Merge braucht Repo-Settings/Labels durch Owner.

## 2026-06-01 - Release resolver prerelease support (slice)

- Entscheidung: `scripts/resolve-release-version.sh` erweitert auf SemVer-Prereleases (`x.y.z-alpha.N`, `x.y.z-beta.N`, `x.y.z-rc.N`) und `release_class` GitHub-Output (`stable|prerelease`).
- Grund: Erster P0-Teil aus `projectleader/todo.md` soll reproduzierbar abgeschlossen werden, bevor Workflow-Gates umgestellt werden.
- Guardrails: Auto-bump-Pfad bleibt stabil (`x.y.z`), Prerelease wird nur ueber expliziten Input/Tag aufgeloest.

## 2026-06-01 - Release channel workflow wiring

- Entscheidung: `release.yml` nutzt `release_class` fuer Release-Erstellung; Prereleases werden mit `--prerelease --latest=false` erstellt/editiert.
- Entscheidung: Public-Deploy-Job in `release.yml` wird fuer `release_class=prerelease` komplett uebersprungen, damit stabile Mirror-Dateien nicht ueberschrieben werden.
- Entscheidung: `public-website.yml` fuehrt fuer Prerelease-Versionen keinen Website-Deploy aus.
- Entscheidung: `scripts/sync-release-version.py` setzt Extension-Manifest auf numerisches Core-`version` und volle Produktversion in `version_name`.
- Grund: Stable-Artefakte und `latest`-Signal muessen vor Prerelease-Ueberschreiben geschuetzt bleiben; Extension-Manifest muss kompatibel numerisch bleiben.

## 2026-06-01 - Thin-client installer apt retry hardening

- Entscheidung: Thin-client live-build installiert Paketabhängigkeiten in den hooks mit Retry-Wrappern und `--fix-missing`.
- Entscheidung: Eine zusätzliche `apt.conf.d` im live-build-chroot setzt `Acquire::Retries=5` und `Acquire::https::Timeout=60`.
- Grund: Transiente Deb-/OpenSSL-Resets beim Paketdownload sollen nicht mehr den kompletten Installer-Artifact-Build abbrechen.

## 2026-06-01 - Public prerelease download channels

- Entscheidung: Stable und prerelease Artefakte werden auf beagle-os.com getrennt publiziert, statt Stable-`latest` zu überschreiben.
- Entscheidung: Prerelease-Artefakte liegen unter `beagle-updates/prereleases/<version>/` und erhalten ein eigenes `beagle-downloads-prerelease-status.json`.
- Entscheidung: Die Download-Seite zeigt beide Kanäle gleichzeitig an und lädt sie ueber einen wiederverwendbaren Status-Widget-Code.
- Grund: Alpha/Beta/RC sollen öffentlich downloadbar sein, ohne die stabile Downloadlinie zu verwässern oder zu überschreiben.

## 2026-06-23 - Thinclient stream startup waits are nonblocking by default

- Entscheidung: Die BeagleStream-Manager-Registrierung darf den direkten VM-Desktop-Stream nicht mehr blockieren, wenn der Client bereits stream-ready ist; blockierendes Warten gibt es nur noch per `PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_REGISTER_WAIT_REQUIRED=1`.
- Entscheidung: Die Stream-Startanzeige muss ihren UI-Prozess pruefen, in ein persistentes UI-Log schreiben und auf `zenity`/`xmessage` zurueckfallen, statt bei Browserproblemen still zu verschwinden.
- Entscheidung: Live-USB-Update-Scans, die wegen vollem Medium RAM-Cache-Downloads bewusst verschieben, sind ein `deferred` Zustand mit Exit 0 und kein systemd-Failure.
- Grund: Der lokale Thinclient hat nach erkennbarem Stream-Ready mehrere Minuten in `register-wait` verloren und dadurch die sichtbare Ladeanzeige/Boot-to-stream Experience unzuverlaessig gemacht.

## 2026-06-23 - PairStatus requires local TLS-ready host config

- Entscheidung: `PairStatus=1` aus `serverinfo` gilt im BeagleStream-Launcher nur noch als ready, wenn die lokale BeagleStream-Host-Konfiguration vollstaendig ist oder per `sync_beagle_stream_client_host_from_serverinfo_probe` repariert werden kann.
- Entscheidung: Der Stream-Watchdog beendet einen laufenden Client bei App-/TLS-/Pairing-Fehlern im Log aktiv, damit die bestehende Restart-/Repair-Schleife greift.
- Grund: Ein frischer no-hotpatch Live-Boot erzeugte neue Client-Credentials ohne lokalen `srvcert`; der Server meldete trotzdem `PairStatus=1`, der Streamprozess blieb mit SSL/App-Lookup-Fehlern am Leben und wurde nicht repariert.

## 2026-06-24 - Fresh clients bootstrap local BeagleStream credentials

- Entscheidung: Der Runtime-Pfad erzeugt vor Manager-Registrierung, Pairing und Direct-/Hostless-Stream eine lokale BeagleStream-QSettings-Konfiguration mit Client-Zertifikat, Key und `uniqueid`, falls noch keine existiert.
- Entscheidung: Ein explizit gesetzter `PVE_THIN_CLIENT_BEAGLE_STREAM_CLIENT_CONFIG` Pfad ist autoritativ; ein unlesbarer Pfad faellt nicht still auf fremde User-Konfigurationen zurueck.
- Entscheidung: Manager-`pairing_mode=token` wird als erfolgreiche Token-Kopplung behandelt. Der alte PIN-Kompatibilitaets-Handshake laeuft nur noch fuer `pin-compat`.
- Grund: Der lokale no-hotpatch-Boot aus Slot `b` blieb bei Schritt 6 stehen, weil der frische Client vor dem Manager-Exchange keine lokale Client-Credentials hatte und der Token-Modus faelschlich in den PIN-Pfad weiterlief.

## 2026-12-12 – Löschbestätigung und getrennte Release-Kanäle

Nach einem Verbindungsabbruch prüft das Dashboard die angeforderte VM-ID mit lesenden Anfragen. Ein weiterer Löschauftrag könnte bei Wiederverwendung der ID eine andere VM treffen. Der Release-Publizierer schützt den Vorschaukanal beim Abgleich des Stable-Verzeichnisses und veröffentlicht das jeweilige Kanalmanifest nach dem Dateitransfer.
